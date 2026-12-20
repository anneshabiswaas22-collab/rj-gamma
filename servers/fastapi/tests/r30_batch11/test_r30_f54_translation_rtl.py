"""Automated positive and negative regression tests for R30-F54 Multilingual Slide Translation & RTL Mirror."""

from __future__ import annotations

import asyncio

import models.sql.r30_f54_translation_rtl  # noqa: F401
import pytest
from api.v2.r30_batch11.r30_f54_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch11 import r30_f54_translation_rtl as f54_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f54_test.db'}"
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
    f54_mod.BREAKER._failures.clear()
    f54_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f54_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f54"),
        json={"deck_id": "d1", "source_lang": "en", "target_lang": "ar", "slide_count": 30},
    )
    assert res_forbidden.status_code == 403


def test_f54_crud_rtl_f45_reflow_sla_idempotency_tenant_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "deck_id": "deck-global-q4",
        "source_lang": "en",
        "target_lang": "ar",
        "slide_count": 30,
        "text_expansion_pct": 18.5,
        "ast_nodes": [{"id": "n1", "text": "Atelier Platform", "align": "left"}],
        "glossary_terms": [
            {"source_term": "Atelier", "locked_target_term": "أتيليه"},
        ],
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f54-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["rtl_mirrored"] is True
    assert body["f45_reflow_applied"] is True
    assert body["glossary_terms_locked"] == 1
    assert body["translation_latency_sec"] < 15.0
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f54_mod.EVENT_TYPE
    assert body["translated_ast"][0]["dir"] == "rtl"
    assert body["translated_ast"][0]["align"] == "right"
    assert "أتيليه" in body["translated_ast"][0]["text"]
    item_id = body["id"]

    # Idempotency dedup -> 200
    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f54-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # List & get -> 200 with Cache-Control: no-store
    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 1

    res_get = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_get.status_code == 200
    assert res_get.headers.get("Cache-Control") == "no-store"

    # Cross-tenant isolation -> 404
    assert client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")).status_code == 404

    # Optimistic lock conflict -> 409
    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "archived"},
        ).status_code
        == 409
    )

    # Valid update -> 200 (switch to LTR language)
    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "target_lang": "fr", "status": "reviewed"},
    )
    assert res_ok.status_code == 200
    assert res_ok.headers.get("Cache-Control") == "no-store"
    assert res_ok.json()["version"] == 2
    assert res_ok.json()["rtl_mirrored"] is False
    assert res_ok.json()["status"] == "reviewed"

    # Cascading delete -> 200
    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.headers.get("Cache-Control") == "no-store"
    assert res_del.json()["cascade_deleted_glossary_locks"] is True


def test_f54_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-54"),
        json={
            "deck_id": "d1",
            "source_lang": "en",
            "target_lang": "ar",
            "dependency_nodes": ["translate", "reflow"],
            "dependency_edges": [["translate", "reflow"], ["reflow", "translate"]],
        },
    )
    assert res_cyc.status_code == 400

    for prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
        res_sse = client.get(f"{prefix}/events/stream", headers=_headers("tenant-a", role="viewer"))
        assert res_sse.status_code == 200
        assert "text/event-stream" in res_sse.headers["content-type"]
        assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f54_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f54_mod.LIMITER, "refill_per_sec", 0.01)
    f54_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-54", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
