"""Positive and negative regression tests for R30-F42 (Live R37 SQL BI & R07 Auto-Refresh Charts)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch9.r30_f42_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch9.r30_f42_live_bi_charts import (
    CIRCUIT_BREAKER,
    EVENT_TYPE,
    LIMITER,
    F42DomainError,
    _signing_secret,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f42_live_bi_charts import (  # noqa: F401
    ChartRefreshSnapshotF42,
    LiveChartBindingF42,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def f42_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f42-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_F42_SECRET", "test-f42-sign-secret-0123456789abcdef")
    CIRCUIT_BREAKER.reset()
    LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f42.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(router)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _hdrs(tenant_id: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant_id, actor_id=f"u-{tenant_id}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def _valid_payload(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "chart_title": "Quarterly ARR by Segment",
        "sql_query": "SELECT segment, SUM(arr) AS total_arr FROM revenue_mart GROUP BY segment",
        "chart_engine": "echarts",
        "acl_policy_id": "r22:finance-read",
        "refresh_sla_ms": 3000,
        "takeaway_callout": "Enterprise ARR rose 21% YoY.",
        "chart_count": 20,
    }
    base.update(overrides)
    return base


def test_f42_auth_rbac_and_unsafe_sql_guard(f42_client: TestClient) -> None:
    # 401 unauthenticated
    r_unauth = f42_client.post(PRIMARY_PREFIX, json=_valid_payload())
    assert r_unauth.status_code == 401
    assert "no-store" in r_unauth.headers.get("cache-control", "")

    # 403 viewer write denied
    r_viewer = f42_client.post(PRIMARY_PREFIX, headers=_hdrs(role="viewer", idem="v-1"), json=_valid_payload())
    assert r_viewer.status_code == 403
    assert "no-store" in r_viewer.headers.get("cache-control", "")

    # 400 unsafe SQL DML/DDL rejection
    for bad_sql in (
        "DROP TABLE revenue_mart",
        "DELETE FROM revenue_mart WHERE id = 1",
        "UPDATE revenue_mart SET arr = 0",
        "INSERT INTO revenue_mart VALUES (1, 2)",
        "ALTER TABLE revenue_mart ADD COLUMN x INT",
        "TRUNCATE TABLE revenue_mart",
    ):
        r_bad = f42_client.post(
            PRIMARY_PREFIX,
            headers=_hdrs(role="editor", idem=f"sql-{bad_sql.split()[0].lower()}"),
            json=_valid_payload(sql_query=bad_sql),
        )
        assert r_bad.status_code == 400, f"Expected 400 for {bad_sql}, got {r_bad.status_code}"
        assert "no-store" in r_bad.headers.get("cache-control", "")

    # 400 DAG cycle rejection via Kahn's algorithm
    r_cycle = f42_client.post(
        PRIMARY_PREFIX,
        headers=_hdrs(role="editor", idem="dag-cycle-1"),
        json=_valid_payload(dependency_edges=[["c1", "c2"], ["c2", "c3"], ["c3", "c1"]]),
    )
    assert r_cycle.status_code == 400
    assert r_cycle.json()["code"] == "R30_F42_DAG_CYCLE"


def test_f42_crud_idempotency_tenant_isolation_lock_sse_and_delete(f42_client: TestClient) -> None:
    # 201 create
    r1 = f42_client.post(PRIMARY_PREFIX, headers=_hdrs("tenant-a", "editor", "f42-idem-1"), json=_valid_payload())
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    bid = body["id"]
    assert body["last_refresh_ms"] < 3000.0
    assert body["cloudevent"]["specversion"] == "1.0"
    assert body["cloudevent"]["type"] == EVENT_TYPE
    assert verify_hmac_checksum(body["audit_checksum"], "tenant-a", "f42-idem-1", body["status"], body["payload_hash"])

    # Idempotency dedup (200 replay)
    r2 = f42_client.post(PRIMARY_PREFIX, headers=_hdrs("tenant-a", "editor", "f42-idem-1"), json=_valid_payload())
    assert r2.status_code == 200
    assert r2.json()["id"] == bid

    # 200 list + get on primary and alias prefixes
    r_list = f42_client.get(ALIAS_PREFIX, headers=_hdrs("tenant-a", "viewer"))
    assert r_list.status_code == 200
    assert "no-store" in r_list.headers.get("cache-control", "")
    assert r_list.json()["total"] == 1

    r_get = f42_client.get(f"{PRIMARY_PREFIX}/{bid}", headers=_hdrs("tenant-a", "viewer"))
    assert r_get.status_code == 200
    assert "no-store" in r_get.headers.get("cache-control", "")

    # Tenant isolation (404 across tenants)
    assert f42_client.get(f"{PRIMARY_PREFIX}/{bid}", headers=_hdrs("tenant-b", "viewer")).status_code == 404
    assert f42_client.get(f"{ALIAS_PREFIX}/{bid}", headers=_hdrs("tenant-b", "editor")).status_code == 404

    # 200 PATCH + timeout fallback tag
    r_patch = f42_client.patch(
        f"{PRIMARY_PREFIX}/{bid}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "takeaway_callout": "Updated takeaway", "simulate_timeout": True},
    )
    assert r_patch.status_code == 200
    assert "no-store" in r_patch.headers.get("cache-control", "")
    assert r_patch.json()["version"] == 2
    assert r_patch.json()["cached_snapshot_tag"] == "cached_snapshot"

    # 409 optimistic lock conflict
    r_conflict = f42_client.patch(
        f"{PRIMARY_PREFIX}/{bid}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "chart_title": "Stale Update"},
    )
    assert r_conflict.status_code == 409
    assert "no-store" in r_conflict.headers.get("cache-control", "")

    # CloudEvent / SSE stream
    r_sse = f42_client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_hdrs("tenant-a", "viewer"))
    assert r_sse.status_code == 200
    assert "no-store" in r_sse.headers.get("cache-control", "")
    assert EVENT_TYPE in r_sse.text

    # 200 DELETE cascade
    r_del = f42_client.delete(f"{PRIMARY_PREFIX}/{bid}", headers=_hdrs("tenant-a", "editor"))
    assert r_del.status_code == 200
    assert "no-store" in r_del.headers.get("cache-control", "")
    assert f42_client.get(f"{PRIMARY_PREFIX}/{bid}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f42_rate_limit_and_production_secret_guard(
    f42_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(LIMITER, "capacity", 5.0)
    monkeypatch.setattr(LIMITER, "refill_per_sec", 0.01)
    LIMITER.reset()

    statuses = [
        f42_client.post(
            PRIMARY_PREFIX,
            headers=_hdrs("tenant-rl", "editor", f"rl-{i}"),
            json=_valid_payload(),
        ).status_code
        for i in range(7)
    ]
    assert 429 in statuses

    # Fail-closed production secret check
    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.delenv("RJ_GAMMA_F42_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    with pytest.raises(F42DomainError) as exc_info:
        _signing_secret()
    assert exc_info.value.status_code == 500
