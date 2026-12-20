"""Automated positive and negative regression tests for R30-F58 Cognitive-Load Critic."""

from __future__ import annotations

import asyncio

import models.sql.r30_f58_cognitive_load_critic  # noqa: F401
import pytest
from api.v2.r30_batch12.r30_f58_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch12 import r30_f58_cognitive_load_critic as f58_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f58_test.db'}"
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
    f58_mod.BREAKER._failures.clear()
    f58_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f58_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f58"),
        json={"deck_id": "d1", "slides": [{"slide_index": 0, "word_count": 40}]},
    )
    assert res_forbidden.status_code == 403


def test_f58_crud_wall_of_text_remix_idempotency_isolation_and_lock(client: TestClient):
    payload = {
        "deck_id": "deck-exec-1",
        "slides": [
            {"slide_index": 0, "word_count": 45},
            {"slide_index": 1, "word_count": 90},
            {"slide_index": 2, "word_count": 150},
        ],
    }
    res1 = client.post(
        PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f58-1"), json=payload
    )
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["slide_count"] == 3
    assert body["overloaded_slides_count"] == 2
    assert body["recommended_layout_remix"] == "bullet_to_diagram"
    assert 0.0 <= body["cognitive_load_score"] <= 100.0
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f58_mod.EVENT_TYPE
    grades = {f["slide_index"]: f["density_grade"] for f in body["findings"]}
    assert grades == {0: "optimal", 1: "dense", 2: "wall_of_text"}
    item_id = body["id"]

    res_dup = client.post(
        PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f58-1"), json=payload
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 1

    res_get = client.get(f"{ALIAS_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_get.status_code == 200
    assert res_get.headers.get("Cache-Control") == "no-store"

    assert (
        client.get(
            f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")
        ).status_code
        == 404
    )

    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "remixed"},
        ).status_code
        == 409
    )

    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "status": "remixed"},
    )
    assert res_ok.status_code == 200
    assert res_ok.headers.get("Cache-Control") == "no-store"
    assert res_ok.json()["version"] == 2
    assert res_ok.json()["status"] == "remixed"

    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.headers.get("Cache-Control") == "no-store"
    assert res_del.json()["cascade_deleted_findings"] is True

    assert (
        client.get(
            f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer")
        ).status_code
        == 404
    )


def test_f58_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-58"),
        json={
            "deck_id": "d1",
            "slides": [{"slide_index": 0, "word_count": 30}],
            "dependency_nodes": ["s0", "s1"],
            "dependency_edges": [["s0", "s1"], ["s1", "s0"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(
        f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer")
    )
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f58_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f58_mod.LIMITER, "refill_per_sec", 0.01)
    f58_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-58", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
