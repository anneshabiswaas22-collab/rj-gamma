"""Comprehensive positive & negative regression tests for R30-F15 (Automated Contract, Load & Regression CI Suite)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch3.r30_f15_router import API_V2_R30_F15_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch3.r30_f15_ci_suite import (
    EVENT_TYPE,
    F15_RATE_LIMITER,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f15_ci_suite import (  # noqa: F401
    RjGammaCiDriftFindingF15,
    RjGammaCiQualitySnapshotF15,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/automated-contract-load-regression-ci-suite"


@pytest.fixture()
def f15_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f15-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f15-auth-secret-0123456789abcdef")
    F15_RATE_LIMITER.reset()

    db_path = tmp_path / "f15_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F15_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(actor_id=f"usr_{tenant_id}_{role}", tenant_id=tenant_id, roles=[role])
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f15_auth_and_rbac_fail_closed(f15_client: TestClient) -> None:
    res = f15_client.post(BASE_URL, json={"suite_name": "nightly"})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer = f15_client.post(BASE_URL, headers=_auth_headers("tenant-a", role="viewer", idem="i1"), json={"suite_name": "nightly"})
    assert viewer.status_code == 403


def test_f15_contract_drift_idor_and_idempotency(f15_client: TestClient) -> None:
    assert f15_client.post(BASE_URL, headers=_auth_headers("tenant-a", role="editor"), json={"suite_name": "nightly"}).status_code == 400

    payload = {
        "suite_name": "pr-gate-batch3",
        "baseline_schema": {"/v2/decks.id": "string", "/v2/decks.count": "integer"},
        "candidate_schema": {"/v2/decks.id": "integer", "/v2/decks.extra": "boolean"},
        "idor_probes": [
            {"endpoint": "/v2/decks/1", "owner_tenant": "t1", "attacker_tenant": "t2", "observed_status_code": 200},
            {"endpoint": "/v2/decks/2", "owner_tenant": "t1", "attacker_tenant": "t2", "observed_status_code": 404},
        ],
        "load_samples": [{"endpoint": "/v2/decks", "p95_latency_ms": 110.0, "error_rate_pct": 0.0, "sla_p95_budget_ms": 250.0}],
        "pipeline_runtime_seconds": 180.0,
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f15-001")
    created = f15_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "FAILED"
    assert body["breaking_drift_count"] == 2
    assert body["idor_violations_count"] == 1
    assert body["sla_within_8_min"] is True
    assert body["checksum_valid"] is True

    replay = f15_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f15_client.post(BASE_URL, headers=headers, json={**payload, "suite_name": "other-suite"})
    assert conflict.status_code == 409


def test_f15_lifecycle_idor_optimistic_lock_sse_and_degraded(f15_client: TestClient) -> None:
    created = f15_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f15-pass"),
        json={
            "suite_name": "clean-release",
            "baseline_schema": {"/v2/decks.id": "string"},
            "candidate_schema": {"/v2/decks.id": "string"},
            "idor_probes": [{"endpoint": "/v2/decks/1", "owner_tenant": "t1", "attacker_tenant": "t2", "observed_status_code": 404}],
            "pipeline_runtime_seconds": 95.0,
        },
    )
    assert created.status_code == 201
    assert created.json()["status"] == "PASSED"
    snap_id = created.json()["snapshot_id"]

    assert f15_client.get(f"{BASE_URL}/{snap_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code == 404
    assert f15_client.patch(f"{BASE_URL}/{snap_id}", headers=_auth_headers("tenant-a", role="editor"), json={"expected_version": 99, "status": "WAIVED"}).status_code == 409

    patched = f15_client.patch(
        f"{BASE_URL}/{snap_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "status": "WAIVED", "waiver_reason": "Approved release exception"},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["checksum_valid"] is True

    sse = f15_client.get(f"{BASE_URL}/{snap_id}/stream", headers=_auth_headers("tenant-a", role="viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    degraded = f15_client.post(
        BASE_URL,
        headers={**_auth_headers("tenant-a", role="editor", idem="idem-f15-deg"), "X-Simulate-CI-Degradation": "true"},
        json={"suite_name": "degraded-check"},
    )
    assert degraded.status_code == 201
    assert degraded.json()["status"] == "DEGRADED_FALLBACK"

    assert f15_client.delete(f"{BASE_URL}/{snap_id}", headers=_auth_headers("tenant-a", role="editor")).status_code == 403
    deleted = f15_client.delete(f"{BASE_URL}/{snap_id}", headers=_auth_headers("tenant-a", role="admin"))
    assert deleted.status_code == 200
    assert deleted.json()["findings_audit_preserved"] is True

    F15_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f15_client.post(BASE_URL, headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"), json={"suite_name": "rl"})
    assert rl.status_code == 429
