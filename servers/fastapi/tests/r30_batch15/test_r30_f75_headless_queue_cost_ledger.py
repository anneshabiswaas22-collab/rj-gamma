"""Automated positive and negative regression tests for R30-F75 Headless Queue & Cost Ledger."""

from __future__ import annotations

import asyncio

import models.sql.r30_f75_headless_queue_cost_ledger  # noqa: F401
import pytest
from api.v2.r30_batch15.r30_f75_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch15 import r30_f75_headless_queue_cost_ledger as f75_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f75.db"
    engine = create_async_engine(db_url, echo=False)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())
    app = FastAPI()
    app.include_router(router)

    async def _override_session():
        async with session_factory() as sess:
            yield sess

    app.dependency_overrides[get_async_session] = _override_session
    f75_mod.BREAKER._failures.clear()
    f75_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(tenant_id=tenant, actor_id="actor-1", roles=[role])
    hdrs = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
    if idem:
        hdrs["Idempotency-Key"] = idem
    return hdrs


def _sample_payload() -> dict:
    return {
        "batch_name": "Q4 Enterprise ABM Run",
        "deck_count": 100,
        "model_tier": "balanced",
        "tenant_budget_cap_usd": 25.0,
        "queue_name": "decks-priority",
        "dependency_nodes": ["enqueue", "render", "ledger"],
        "dependency_edges": [["enqueue", "render"], ["render", "ledger"]],
    }


def test_r30_f75_crud_idempotency_optimistic_lock_and_isolation(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer"))
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f75-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["estimated_cost_usd"] == 12.0
    assert len(body["ledger_entries"]) == 1
    assert body["cloudevent"]["specversion"] == "1.0"
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f75-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(tenant="tenant-b", role="viewer"))
    assert cross_tenant.status_code == 404

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "status": "completed"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "status": "running"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["status"] == "running"

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "headless_queue_cost_ledger" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_r30_f75_budget_cap_cycle_and_resilience_controls(client: TestClient) -> None:
    over_budget = _sample_payload()
    over_budget["model_tier"] = "frontier"
    over_budget["deck_count"] = 200
    over_budget["tenant_budget_cap_usd"] = 10.0
    assert client.post(PRIMARY_PREFIX, json=over_budget, headers=_headers(idem="f75-cap")).status_code == 400

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["enqueue", "render"], ["render", "enqueue"]]
    assert client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f75-cycle")).status_code == 400

    for _ in range(5):
        f75_mod.BREAKER.record_failure("tenant-cb")
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")).status_code == 503

    f75_mod.LIMITER._state["tenant-rl"] = (0.0, f75_mod.time.monotonic())
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")).status_code == 429
