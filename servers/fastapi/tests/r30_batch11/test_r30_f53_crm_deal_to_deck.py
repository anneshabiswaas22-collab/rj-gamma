"""Automated positive and negative regression tests for R30-F53 Bidirectional R26 CRM Deal-to-Deck Engine."""

from __future__ import annotations

import asyncio

import models.sql.r30_f53_crm_deal_to_deck  # noqa: F401
import pytest
from api.v2.r30_batch11.r30_f53_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch11 import r30_f53_crm_deal_to_deck as f53_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f53_test.db'}"
    engine = create_async_engine(db_url)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(router)

    async def _override_session():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override_session

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())
    f53_mod.BREAKER._failures.clear()
    f53_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f53_auth_rbac_and_unverified_deal_perm(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_role = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f53"),
        json={
            "deal_id": "deal-1",
            "account_name": "Acme Corp",
            "r10_call_summary_id": "call-1",
        },
    )
    assert res_role.status_code == 403

    res_perm = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="editor", idem="perm-deny-f53"),
        json={
            "deal_id": "deal-1",
            "account_name": "Acme Corp",
            "r10_call_summary_id": "call-1",
            "rebac_deal_perm_verified": False,
        },
    )
    assert res_perm.status_code == 403


def test_f53_crud_sla_sparse_crm_idempotency_tenant_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "deal_id": "deal-r26-42",
        "account_name": "Globex Industries",
        "r10_call_summary_id": "r10-sum-77",
        "crm_data_sparse": False,
        "rebac_deal_perm_verified": True,
        "pain_points": ["Manual reporting", "Slow close cycles"],
        "value_drivers": ["Automated sync", "Executive visibility"],
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f53-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["generation_latency_sec"] < 20.0
    assert body["status"] == "synthesized"
    assert body["clarifying_questions"] == []
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f53_mod.EVENT_TYPE
    item_id = body["id"]

    # Sparse CRM context returns exactly 3 clarifying questions
    res_sparse = client.post(
        ALIAS_PREFIX,
        headers=_headers("tenant-a", idem="idem-f53-sparse"),
        json={**payload, "crm_data_sparse": True},
    )
    assert res_sparse.status_code == 201
    assert res_sparse.headers.get("Cache-Control") == "no-store"
    sparse_body = res_sparse.json()
    assert sparse_body["status"] == "needs_rep_input"
    assert len(sparse_body["clarifying_questions"]) == 3

    # Idempotency dedup -> 200
    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f53-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # List & Get -> 200
    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 2

    res_get = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_get.status_code == 200
    assert res_get.json()["id"] == item_id

    # Cross-tenant isolation -> 404
    assert client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")).status_code == 404

    # Optimistic lock conflict -> 409
    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "synced"},
        ).status_code
        == 409
    )

    # Valid PATCH -> 200
    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={
            "expected_version": 1,
            "sync_direction": "deck_to_crm",
            "status": "synced",
        },
    )
    assert res_ok.status_code == 200
    assert res_ok.headers.get("Cache-Control") == "no-store"
    assert res_ok.json()["version"] == 2
    assert res_ok.json()["status"] == "synced"

    # Cascading DELETE -> 200
    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.headers.get("Cache-Control") == "no-store"
    assert res_del.json()["cascade_deleted_sync_events"] is True


def test_f53_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-53"),
        json={
            "deal_id": "deal-cyc",
            "account_name": "Cycle Corp",
            "r10_call_summary_id": "r10-cyc",
            "dependency_nodes": ["crm_sync", "deck_synth"],
            "dependency_edges": [["crm_sync", "deck_synth"], ["deck_synth", "crm_sync"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f53_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f53_mod.LIMITER, "refill_per_sec", 0.01)
    f53_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-53", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
