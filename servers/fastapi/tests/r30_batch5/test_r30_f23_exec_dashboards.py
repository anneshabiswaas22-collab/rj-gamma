"""Comprehensive positive & negative regression tests for R30-F23 (R37 Embedded Analytics & Executive Dashboards)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch5.r30_f23_router import API_V2_R30_F23_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch5.r30_f23_exec_dashboards import (
    EVENT_TYPE,
    F23_CIRCUIT_BREAKER,
    F23_RATE_LIMITER,
    SCHEMA_VERSION,
    F23DomainError,
    kahn_topological_sort,
    verify_scoped_embed_token,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f23_exec_dashboards import (  # noqa: F401
    RjGammaDashboardWidgetF23,
    RjGammaExecDashboardF23,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r37-embedded-analytics-executive-dashboards"


@pytest.fixture()
def f23_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f23-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f23-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_ANALYTICS_SIGNING_SECRET", "test-f23-analytics-secret-0123456789abcdef")
    F23_RATE_LIMITER.reset()
    F23_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f23_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F23_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f23_auth_rbac_and_missing_idempotency(f23_client: TestClient) -> None:
    res = f23_client.post(BASE_URL, json={"dashboard_name": "Board Deck"})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer = f23_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="i1"),
        json={"dashboard_name": "Board Deck"},
    )
    assert viewer.status_code == 403

    missing_idem = f23_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"dashboard_name": "Board Deck"},
    )
    assert missing_idem.status_code == 400


def test_f23_dag_validation_and_cycle_rejection(f23_client: TestClient) -> None:
    cycle_payload = {
        "dashboard_name": "Cyclic Dashboard",
        "widgets": [
            {"widget_key": "a", "metric_type": "revenue_mrr", "depends_on": ["b"]},
            {"widget_key": "b", "metric_type": "retention_nrr", "depends_on": ["a"]},
        ],
    }
    res = f23_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-cycle-1"),
        json=cycle_payload,
    )
    assert res.status_code == 400
    assert res.json()["code"] == "R30_DAG_CYCLE_DETECTED"

    with pytest.raises(F23DomainError) as exc_info:
        kahn_topological_sort([{"widget_key": "self", "depends_on": ["self"]}])
    assert exc_info.value.http_status == 400
    assert exc_info.value.code == "R30_DAG_CYCLE_DETECTED"

    unknown_dep = f23_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-unknown-1"),
        json={
            "dashboard_name": "Missing Dep",
            "widgets": [{"widget_key": "a", "metric_type": "custom_kpi", "depends_on": ["ghost"]}],
        },
    )
    assert unknown_dep.status_code == 400
    assert unknown_dep.json()["code"] == "R30_UNKNOWN_WIDGET_DEPENDENCY"


def test_f23_idempotency_kpi_aggregation_and_embed_token(f23_client: TestClient) -> None:
    payload = {
        "dashboard_name": "Executive Revenue",
        "widgets": [
            {"widget_key": "mrr", "metric_type": "revenue_mrr", "depends_on": [], "config": {"value": 100.5}},
            {"widget_key": "seats", "metric_type": "active_seats", "depends_on": [], "config": {"value": 42}},
            {"widget_key": "nrr", "metric_type": "retention_nrr", "depends_on": ["mrr", "seats"], "config": {"value": 118.2}},
        ],
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f23-001")

    created = f23_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["checksum_valid"] is True
    assert body["render_plan"]["dag_valid"] is True
    assert body["render_plan"]["topological_order"] == ["mrr", "seats", "nrr"]
    assert body["render_plan"]["execution_waves"] == [["mrr", "seats"], ["nrr"]]
    assert body["render_plan_sla_ok"] is True
    assert body["kpi_aggregation"]["widget_count"] == 3
    assert body["kpi_aggregation"]["total_metric_value"] == 260.7
    dash_id = body["dashboard_id"]

    replay = f23_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f23_client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "dashboard_name": "Different Name"},
    )
    assert conflict.status_code == 409

    mint = f23_client.post(
        f"{BASE_URL}/{dash_id}/embed-token",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"scopes": ["dashboard:read", "kpi:read"], "ttl_seconds": 600, "allowed_origins": ["https://app.example.com"]},
    )
    assert mint.status_code == 201
    mint_body = mint.json()
    assert mint_body["token_hmac"]
    ok, msg, claims = verify_scoped_embed_token(
        mint_body["token"],
        expected_dashboard_id=dash_id,
        expected_tenant_id="tenant-a",
        required_scope="kpi:read",
    )
    assert ok is True
    assert msg == "ok"
    assert claims is not None
    assert claims["dashboard_id"] == dash_id

    bad_scope_ok, _, _ = verify_scoped_embed_token(
        mint_body["token"],
        expected_dashboard_id=dash_id,
        expected_tenant_id="tenant-b",
    )
    assert bad_scope_ok is False


def test_f23_lifecycle_idor_optimistic_lock_sse_delete_and_rate_limit(f23_client: TestClient) -> None:
    created = f23_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f23-life"),
        json={
            "dashboard_name": "Lifecycle Board",
            "widgets": [{"widget_key": "k1", "metric_type": "custom_kpi", "depends_on": [], "config": {"value": 10}}],
        },
    )
    assert created.status_code == 201
    dash_id = created.json()["dashboard_id"]

    listing = f23_client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listing.status_code == 200
    assert listing.json()["count"] == 1

    assert (
        f23_client.get(f"{BASE_URL}/{dash_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code
        == 404
    )
    assert (
        f23_client.patch(
            f"{BASE_URL}/{dash_id}",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 99, "dashboard_name": "Stale"},
        ).status_code
        == 409
    )

    patched = f23_client.patch(
        f"{BASE_URL}/{dash_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "dashboard_name": "Lifecycle Board v2"},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["dashboard_name"] == "Lifecycle Board v2"
    assert patched.json()["checksum_valid"] is True

    sse = f23_client.get(
        f"{BASE_URL}/{dash_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert EVENT_TYPE in sse.text

    assert (
        f23_client.delete(f"{BASE_URL}/{dash_id}", headers=_auth_headers("tenant-a", role="editor")).status_code
        == 403
    )
    deleted = f23_client.delete(
        f"{BASE_URL}/{dash_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "DELETED"

    assert (
        f23_client.get(f"{BASE_URL}/{dash_id}", headers=_auth_headers("tenant-a", role="viewer")).status_code
        == 404
    )

    F23_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f23_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={"dashboard_name": "Rate Limited"},
    )
    assert rl.status_code == 429
