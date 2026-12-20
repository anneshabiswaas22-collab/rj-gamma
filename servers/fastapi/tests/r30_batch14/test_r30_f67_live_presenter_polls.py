"""Automated positive and negative regression tests for R30-F67 Live Presenter Mode."""

from __future__ import annotations

import asyncio

import models.sql.r30_f67_live_presenter_polls  # noqa: F401
import pytest
from api.v2.r30_batch14.r30_f67_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch14 import r30_f67_live_presenter_polls as f67_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f67.db"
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
    f67_mod.BREAKER._failures.clear()
    f67_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(
    tenant: str = "tenant-a", role: str = "editor", idem: str | None = None
) -> dict[str, str]:
    token = issue_signed_bearer_token(tenant_id=tenant, actor_id="actor-1", roles=[role])
    hdrs = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
    if idem:
        hdrs["Idempotency-Key"] = idem
    return hdrs


def _sample_payload() -> dict:
    return {
        "deck_id": "deck-keynote-2026",
        "current_slide_index": 1,
        "total_slides": 12,
        "anon_voting_enabled": True,
        "polls": [
            {
                "question": "Which roadmap priority matters most for Q1?",
                "options": ["Live Polls", "Phone Remote", "Offline Export"],
                "is_open": True,
            }
        ],
        "dependency_nodes": ["intro", "poll-1", "outro"],
        "dependency_edges": [["intro", "poll-1"], ["poll-1", "outro"]],
    }


def test_r30_f67_crud_polls_idempotency_optimistic_lock_and_isolation(
    client: TestClient,
) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(
        PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer")
    )
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f67-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["remote_pairing_valid"] is True
    assert body["qr_join_code"].startswith("QR-")
    assert body["cloudevent"]["specversion"] == "1.0"
    assert (
        body["cloudevent"]["type"]
        == "com.atelier.r30.live_presenter_mode_polls_phone_remote.v1"
    )
    assert len(body["polls"]) == 1
    item_id = body["id"]
    poll_id = body["polls"][0]["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f67-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(
        f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(tenant="tenant-b", role="viewer")
    )
    assert cross_tenant.status_code == 404

    vote = client.post(
        f"{PRIMARY_PREFIX}/{item_id}/polls/{poll_id}/vote",
        json={"option_index": 1},
        headers=_headers(role="viewer"),
    )
    assert vote.status_code == 200
    assert vote.json()["vote_counts"] == [0, 1, 0]
    assert vote.json()["total_votes"] == 1

    bad_vote = client.post(
        f"{PRIMARY_PREFIX}/{item_id}/polls/{poll_id}/vote",
        json={"option_index": 9},
        headers=_headers(role="viewer"),
    )
    assert bad_vote.status_code == 400

    extra_poll = client.post(
        f"{ALIAS_PREFIX}/{item_id}/polls",
        json={"question": "Rate pacing", "options": ["Too slow", "Just right", "Fast"]},
        headers=_headers(),
    )
    assert extra_poll.status_code == 201

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "current_slide_index": 2},
        headers=_headers(),
    )
    assert stale.status_code == 409

    bad_slide = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "current_slide_index": 25},
        headers=_headers(),
    )
    assert bad_slide.status_code == 400

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "current_slide_index": 4, "status": "paused"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["current_slide_index"] == 4
    assert updated.json()["status"] == "paused"

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "live_presenter_mode_polls_phone_remote" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_r30_f67_bounds_dag_cycle_and_resilience_controls(client: TestClient) -> None:
    oob = _sample_payload()
    oob["current_slide_index"] = 15
    oob_resp = client.post(PRIMARY_PREFIX, json=oob, headers=_headers(idem="f67-oob"))
    assert oob_resp.status_code == 400

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["intro", "poll-1"], ["poll-1", "intro"]]
    resp = client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f67-cycle"))
    assert resp.status_code == 400

    for _ in range(5):
        f67_mod.BREAKER.record_failure("tenant-cb")
    cb_resp = client.get(
        PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")
    )
    assert cb_resp.status_code == 503

    f67_mod.LIMITER._state["tenant-rl"] = (0.0, f67_mod.time.monotonic())
    rl_resp = client.get(
        PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")
    )
    assert rl_resp.status_code == 429
