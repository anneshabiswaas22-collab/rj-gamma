"""Positive & negative regression tests for R30-F80 (Autonomous Natural-Language AI Execution Engine)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import core.r30_batch16.r30_f80_autonomous_nl_execution as f80_mod
import pytest
from api.v2.r30_batch16.r30_f80_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


def _headers(tenant: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(tenant_id=tenant, roles=[role], actor_id=f"user-{tenant}-{role}")
    h = {"Authorization": f"Bearer {token}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def _sample_payload() -> dict:
    return {
        "prompt_summary": "Update Q4 ARR metrics slide and export executive PPTX",
        "risk_tier": "low",
        "hitl_approved": False,
        "context_notes": "board-deck-q4-confidential",
        "steps": [
            {"action_type": "query_bi", "target_resource": "warehouse/arr_q4"},
            {"action_type": "patch_slide", "target_resource": "deck-q4/slide-2"},
        ],
        "dependency_edges": [["query_bi", "patch_slide"]],
    }


@pytest.fixture()
def client(tmp_path: Path):
    f80_mod.BREAKER.reset()
    f80_mod.LIMITER.reset()
    db_file = tmp_path / "f80_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(router)

    async def _override_session():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def test_r30_f80_crud_auth_isolation_idempotency_locking_and_sse(client: TestClient) -> None:
    assert client.get(PRIMARY_PREFIX).status_code == 401
    assert client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer")).status_code == 403

    created = client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(idem="f80-idem-1"))
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    body = created.json()
    item_id = body["id"]
    assert body["step_count"] == 2
    assert len(body["steps"]) == 2
    assert body["encrypted_context_b64"]

    replay = client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(idem="f80-idem-1"))
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    conflict_payload = _sample_payload()
    conflict_payload["prompt_summary"] = "Different summary for same idempotency key"
    assert client.post(PRIMARY_PREFIX, json=conflict_payload, headers=_headers(idem="f80-idem-1")).status_code == 409

    assert client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(tenant="tenant-b", role="viewer")).status_code == 404

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    patched = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "status": "completed", "hitl_approved": True},
        headers=_headers(),
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["status"] == "completed"

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "status": "halted"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    sse = client.get(f"{PRIMARY_PREFIX}/events", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "autonomous_nl_execution" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer")).status_code == 404


def test_r30_f80_hitl_guard_validation_cycle_and_resilience(client: TestClient) -> None:
    high_risk = _sample_payload()
    high_risk["risk_tier"] = "high"
    high_risk["hitl_approved"] = False
    assert client.post(PRIMARY_PREFIX, json=high_risk, headers=_headers(idem="f80-hitl-block")).status_code == 400

    destructive = _sample_payload()
    destructive["steps"] = [{"action_type": "delete_deck", "target_resource": "deck-q4"}]
    destructive["hitl_approved"] = False
    assert client.post(PRIMARY_PREFIX, json=destructive, headers=_headers(idem="f80-dest-block")).status_code == 400

    bad_action = _sample_payload()
    bad_action["steps"] = [{"action_type": "rm_rf_all", "target_resource": "deck-q4"}]
    assert client.post(PRIMARY_PREFIX, json=bad_action, headers=_headers(idem="f80-bad-act")).status_code == 400

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["step_a", "step_b"], ["step_b", "step_a"]]
    assert client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f80-cycle")).status_code == 400

    for _ in range(5):
        f80_mod.BREAKER.record_failure("tenant-cb")
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")).status_code == 503

    f80_mod.LIMITER._state["tenant-rl"] = (0.0, f80_mod.time.monotonic())
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")).status_code == 429
