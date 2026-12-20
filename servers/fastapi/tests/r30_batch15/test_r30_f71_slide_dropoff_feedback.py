"""Automated positive and negative regression tests for R30-F71 Slide-Performance & Drop-Off Feedback Loop."""

from __future__ import annotations

import asyncio

import models.sql.r30_f71_slide_dropoff_feedback  # noqa: F401
import pytest
from api.v2.r30_batch15.r30_f71_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch15 import r30_f71_slide_dropoff_feedback as f71_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f71.db"
    engine = create_async_engine(db_url, echo=False)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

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
    f71_mod.BREAKER._failures.clear()
    f71_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(
    tenant: str = "tenant-a", role: str = "editor", idem: str | None = None
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        tenant_id=tenant, actor_id="actor-1", roles=[role]
    )
    hdrs = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
    if idem:
        hdrs["Idempotency-Key"] = idem
    return hdrs


def _sample_payload() -> dict:
    return {
        "deck_id": "deck-q4-board",
        "dropoff_threshold_pct": 25.0,
        "slides": [
            {"slide_index": 0, "dwell_seconds": 12.0, "dropoff_pct": 5.0},
            {"slide_index": 1, "dwell_seconds": 4.0, "dropoff_pct": 32.5},
            {"slide_index": 2, "dwell_seconds": 20.0, "dropoff_pct": 52.0},
        ],
        "dependency_nodes": ["ingest_metrics", "score_slides", "emit_feedback"],
        "dependency_edges": [
            ["ingest_metrics", "score_slides"],
            ["score_slides", "emit_feedback"],
        ],
    }


def test_r30_f71_crud_idempotency_optimistic_lock_and_isolation(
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
        headers=_headers(idem="f71-idem-001"),
    )
    assert create_resp.status_code == 201
    assert create_resp.headers.get("cache-control") == "no-store"
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["weak_slide_count"] == 2
    assert body["avg_dwell_seconds"] == 12.0
    assert len(body["slides"]) == 3
    assert body["slides"][0]["needs_rewrite"] is False
    assert body["slides"][1]["needs_rewrite"] is True
    assert body["slides"][2]["needs_rewrite"] is True
    assert body["cloudevent"]["specversion"] == "1.0"
    assert body["cloudevent"]["type"] == f71_mod.EVENT_TYPE
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f71-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers(tenant="tenant-b", role="viewer"),
    )
    assert cross_tenant.status_code == 404

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "status": "rewritten"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={
            "expected_version": 1,
            "dropoff_threshold_pct": 40.0,
            "status": "rewritten",
        },
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["status"] == "rewritten"
    assert updated.json()["weak_slide_count"] == 1

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "slide_dropoff_feedback" in sse.text

    events = client.get(f"{PRIMARY_PREFIX}/events", headers=_headers(role="viewer"))
    assert events.status_code == 200
    assert f71_mod.EVENT_TYPE in events.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_del = client.get(
        f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer")
    )
    assert after_del.status_code == 404


def test_r30_f71_validation_cycle_and_resilience_controls(client: TestClient) -> None:
    empty_slides = _sample_payload()
    empty_slides["slides"] = []
    assert (
        client.post(
            PRIMARY_PREFIX, json=empty_slides, headers=_headers(idem="f71-empty")
        ).status_code
        == 400
    )

    low_dropoff = _sample_payload()
    low_dropoff["slides"][0]["dropoff_pct"] = -1.0
    assert (
        client.post(
            PRIMARY_PREFIX, json=low_dropoff, headers=_headers(idem="f71-low")
        ).status_code
        == 400
    )

    high_dropoff = _sample_payload()
    high_dropoff["slides"][0]["dropoff_pct"] = 101.0
    assert (
        client.post(
            PRIMARY_PREFIX, json=high_dropoff, headers=_headers(idem="f71-high")
        ).status_code
        == 400
    )

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [
        ["ingest_metrics", "score_slides"],
        ["score_slides", "ingest_metrics"],
    ]
    assert (
        client.post(
            PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f71-cycle")
        ).status_code
        == 400
    )

    for _ in range(5):
        f71_mod.BREAKER.record_failure("tenant-cb")
    assert (
        client.get(
            PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")
        ).status_code
        == 503
    )

    f71_mod.LIMITER._state["tenant-rl"] = (0.0, f71_mod.time.monotonic())
    assert (
        client.get(
            PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")
        ).status_code
        == 429
    )


def test_r30_f71_production_fail_closed_secret(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.setenv(
        "RJ_GAMMA_AUTH_SECRET", "prod-auth-secret-32-bytes-minimum-key"
    )
    monkeypatch.delenv("RJ_GAMMA_F71_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f71-prod-fail"),
    )
    assert resp.status_code == 500
