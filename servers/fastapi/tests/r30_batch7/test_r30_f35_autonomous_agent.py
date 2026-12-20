"""Positive and negative regression tests for R30-F35 (Self-Optimizing Autonomous Domain Agent v2)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch7.r30_f35_router import API_V2_R30_F35_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch7.r30_f35_autonomous_agent import (
    F35_CIRCUIT_BREAKER,
    F35_RATE_LIMITER,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f35_autonomous_agent import (  # noqa: F401
    RjGammaAutonomousAgentRunsF35,
    RjGammaAutonomousAgentStepF35,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/self-optimizing-autonomous-domain-agent-v2"


@pytest.fixture()
def f35_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f35-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f35-sign-secret-0123456789abcdef")
    F35_CIRCUIT_BREAKER.reset()
    F35_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f35.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F35_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _hdrs(tenant_id: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(actor_id=f"u-{tenant_id}", tenant_id=tenant_id, roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def _valid_payload() -> dict:
    return {
        "goal": "Prepare Q4 board review deck and validate brand compliance",
        "model_profile": "balanced",
        "max_steps": 5,
        "plan_nodes": [
            {"node_id": "plan", "phase": "plan", "depends_on": [], "summary": "Break down deck outline"},
            {"node_id": "act", "phase": "act", "depends_on": ["plan"], "summary": "Generate slides"},
        ],
    }


def test_f35_auth_rbac_missing_idempotency_and_dag_cycle_rejection(f35_client: TestClient) -> None:
    r401 = f35_client.post(BASE_URL, json=_valid_payload())
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f35_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="f35-v1"), json=_valid_payload())
    assert r403.status_code == 403

    r400 = f35_client.post(BASE_URL, headers=_hdrs(role="editor"), json=_valid_payload())
    assert r400.status_code == 400

    cyclic = _valid_payload()
    cyclic["plan_nodes"] = [
        {"node_id": "a", "phase": "plan", "depends_on": ["b"], "summary": "Cycle A"},
        {"node_id": "b", "phase": "act", "depends_on": ["a"], "summary": "Cycle B"},
    ]
    r_cycle = f35_client.post(BASE_URL, headers=_hdrs(role="editor", idem="f35-cyc"), json=cyclic)
    assert r_cycle.status_code == 400
    assert r_cycle.json()["code"] == "R30_F35_CYCLE_DETECTED"


def test_f35_lifecycle_idempotency_reflect_idor_lock_sse_and_delete(f35_client: TestClient) -> None:
    payload = _valid_payload()
    r1 = f35_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f35-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    assert body["steps_executed"] == 2
    assert body["spinup_sla_ok"] is True
    run_id = body["run_id"]

    # Idempotent replay
    r2 = f35_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f35-idem-1"), json=payload)
    assert r2.status_code == 200
    assert r2.json()["run_id"] == run_id

    # Cross-tenant IDOR blocked
    assert f35_client.get(f"{BASE_URL}/{run_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404

    # Reflection step
    ref = f35_client.post(f"{BASE_URL}/{run_id}/reflect", headers=_hdrs("tenant-a", "editor"))
    assert ref.status_code == 200
    assert ref.json()["steps_executed"] == 3
    assert ref.json()["version"] == 2

    # Optimistic lock conflict (409) & valid patch (200)
    assert (
        f35_client.patch(
            f"{BASE_URL}/{run_id}",
            headers=_hdrs("tenant-a", "editor"),
            json={"expected_version": 1, "status": "PAUSED"},
        ).status_code
        == 409
    )
    ok_patch = f35_client.patch(
        f"{BASE_URL}/{run_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 2, "status": "PAUSED"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 3

    # SSE stream
    sse = f35_client.get(f"{BASE_URL}/{run_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert "com.atelier.r30.self_optimizing_autonomous_domain_agent_v2.v1" in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f35-idem-1", "PAUSED", "abc")

    # Cascading delete
    assert f35_client.delete(f"{BASE_URL}/{run_id}", headers=_hdrs("tenant-a", "editor")).status_code == 200
    assert f35_client.get(f"{BASE_URL}/{run_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404
