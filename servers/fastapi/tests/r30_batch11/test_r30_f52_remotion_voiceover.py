"""Automated positive and negative regression tests for R30-F52 Remotion Video & R02 Voiceover Bridge."""

from __future__ import annotations

import asyncio

import models.sql.r30_f52_remotion_voiceover  # noqa: F401
import pytest
from api.v2.r30_batch11.r30_f52_router import PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch11 import r30_f52_remotion_voiceover as f52_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f52_test.db'}"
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
    f52_mod.BREAKER._failures.clear()
    f52_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f52_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f52"),
        json={"deck_id": "d1", "slide_count": 10, "voice_consent_verified": True},
    )
    assert res_forbidden.status_code == 403


def test_f52_crud_sla_consent_idempotency_tenant_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "deck_id": "deck-launch-video",
        "slide_count": 10,
        "voice_id": "r02-narrator-en-v1",
        "voice_consent_verified": True,
        "pacing_pass_enabled": True,
        "word_timestamp_sync": True,
        "speaker_notes": [f"Narration line for slide {i + 1}" for i in range(10)],
    }

    # Unconsented voice -> 400
    res_unconsented = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f52-no-consent"),
        json={**payload, "voice_consent_verified": False},
    )
    assert res_unconsented.status_code == 400

    # Valid create -> 201 (< 30s SLA for 10 slides)
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f52-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["render_duration_sec"] < 30.0
    assert body["voice_consent_verified"] is True
    assert body["word_timestamp_sync"] is True
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f52_mod.EVENT_TYPE
    assert len(body["scenes"]) == 10
    item_id = body["id"]

    # Idempotency dedup -> 200
    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f52-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # List & Get -> 200
    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.json()["count"] == 1

    res_get = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_get.status_code == 200
    assert len(res_get.json()["scenes"]) == 10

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

    # Valid update -> 200
    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "status": "archived"},
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["version"] == 2

    # Cascading delete -> 200
    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.json()["cascade_deleted_scenes"] is True


def test_f52_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-52"),
        json={
            "deck_id": "d1",
            "voice_consent_verified": True,
            "dependency_nodes": ["export_ast", "voice_sync"],
            "dependency_edges": [["export_ast", "voice_sync"], ["voice_sync", "export_ast"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f52_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f52_mod.LIMITER, "refill_per_sec", 0.01)
    f52_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-52", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
