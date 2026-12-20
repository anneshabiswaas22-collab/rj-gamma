"""Automated positive and negative regression tests for R30-F57 Synced Corporate Slide & Legal-Footer Vault."""

from __future__ import annotations

import asyncio

import models.sql.r30_f57_legal_slide_vault  # noqa: F401
import pytest
from api.v2.r30_batch12.r30_f57_router import PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch12 import r30_f57_legal_slide_vault as f57_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f57_test.db'}"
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
    f57_mod.BREAKER._failures.clear()
    f57_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f57_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f57"),
        json={
            "vault_key": "corp-footer-1",
            "title": "Viewer Blocked",
            "legal_footer_text": "Confidential notice",
        },
    )
    assert res_forbidden.status_code == 403


def test_f57_crud_propagation_legal_lock_idempotency_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "vault_key": "global-legal-footer",
        "title": "Corporate Disclaimer Slide",
        "legal_footer_text": "Confidential — All Rights Reserved 2026.",
        "legal_locked": True,
        "target_deck_ids": ["deck-q4-board", "deck-investor-1"],
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f57-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["linked_decks_count"] == 2
    assert body["legal_locked"] is True
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f57_mod.EVENT_TYPE
    item_id = body["id"]

    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f57-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 1

    assert client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")).status_code == 404

    res_locked = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "legal_footer_text": "Unauthorized edit"},
    )
    assert res_locked.status_code == 403

    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "archived"},
        ).status_code
        == 409
    )

    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={
            "expected_version": 1,
            "legal_footer_text": "Updated Legal Notice 2026.",
            "legal_override": True,
        },
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["version"] == 2
    assert res_ok.json()["legal_footer_text"] == "Updated Legal Notice 2026."

    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.json()["cascade_deleted_propagations"] is True


def test_f57_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-57"),
        json={
            "vault_key": "cyclic-footer",
            "title": "Cyclic Propagation",
            "legal_footer_text": "Notice",
            "dependency_nodes": ["s1", "s2"],
            "dependency_edges": [["s1", "s2"], ["s2", "s1"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f57_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f57_mod.LIMITER, "refill_per_sec", 0.01)
    f57_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-57", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
