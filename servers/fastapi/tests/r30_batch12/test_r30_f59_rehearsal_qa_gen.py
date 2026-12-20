"""Automated positive and negative regression tests for R30-F59 Rehearsal & Q&A Gen."""

from __future__ import annotations

import asyncio

import models.sql.r30_f59_rehearsal_qa_gen  # noqa: F401
import pytest
from api.v2.r30_batch12.r30_f59_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch12 import r30_f59_rehearsal_qa_gen as f59_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f59_test.db'}"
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
    f59_mod.BREAKER._failures.clear()
    f59_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f59_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f59"),
        json={"deck_id": "d1", "target_wpm": 130},
    )
    assert res_forbidden.status_code == 403


def test_f59_crud_wpm_pacing_qa_idempotency_isolation_and_optimistic_lock(client: TestClient):
    notes_s1 = "one two three four five six seven eight nine ten"
    notes_s2 = "eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
    payload = {
        "deck_id": "deck-board-q4",
        "target_wpm": 100,
        "slides": [
            {"slide_index": 0, "speaker_notes": notes_s1},
            {"slide_index": 1, "speaker_notes": notes_s2},
        ],
        "qa_items": [
            {
                "slide_index": 0,
                "question_text": "What is the gross margin bridge to FY target?",
                "suggested_answer": "Infra optimization adds 320bps and services mix adds 110bps.",
                "difficulty": "board",
            },
            {
                "slide_index": 1,
                "question_text": "How defensible is net revenue retention in enterprise?",
                "suggested_answer": "Multi-year contracts account for 78% of ARR with 96% logo retention.",
                "difficulty": "investor",
            },
        ],
        "private_presenter_view": False,
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f59-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["total_words"] == 20
    assert body["estimated_duration_min"] == 0.2
    assert body["adversarial_qa_count"] == 2
    assert len(body["qa_items"]) == 2
    assert body["private_presenter_view"] is True
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f59_mod.EVENT_TYPE
    item_id = body["id"]

    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f59-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 1

    res_get = client.get(f"{ALIAS_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_get.status_code == 200
    assert res_get.headers.get("Cache-Control") == "no-store"
    assert len(res_get.json()["qa_items"]) == 2

    assert client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")).status_code == 404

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
        json={"expected_version": 1, "target_wpm": 200, "status": "rehearsing"},
    )
    assert res_ok.status_code == 200
    assert res_ok.headers.get("Cache-Control") == "no-store"
    assert res_ok.json()["version"] == 2
    assert res_ok.json()["estimated_duration_min"] == 0.1
    assert res_ok.json()["private_presenter_view"] is True

    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.headers.get("Cache-Control") == "no-store"
    assert res_del.json()["cascade_deleted_qa_items"] is True


def test_f59_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-59"),
        json={
            "deck_id": "d1",
            "target_wpm": 135,
            "dependency_nodes": ["s1", "s2"],
            "dependency_edges": [["s1", "s2"], ["s2", "s1"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f59_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f59_mod.LIMITER, "refill_per_sec", 0.01)
    f59_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-59", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
