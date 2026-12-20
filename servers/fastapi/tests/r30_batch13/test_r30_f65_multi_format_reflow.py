"""Automated positive and negative regression tests for R30-F65 Multi-Format Reflow."""

from __future__ import annotations

import asyncio

import models.sql.r30_f65_multi_format_reflow  # noqa: F401
import pytest
from api.v2.r30_batch13.r30_f65_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch13 import r30_f65_multi_format_reflow as f65_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f65.db"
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
    f65_mod.BREAKER._failures.clear()
    f65_mod.LIMITER._state.clear()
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
        "deck_id": "deck-q4-board",
        "title": "Q4 Board Strategy Narrative",
        "source_format": "16:9_deck",
        "target_formats": ["16:9_deck", "a4_memo", "mobile_vertical_9_16"],
        "semantic_ast": [
            {"block_id": "b1", "kind": "heading", "text": "Executive Revenue Summary", "priority": 1},
            {"block_id": "b2", "kind": "metric", "text": "ARR grew 42% YoY to $18.4M", "priority": 2},
            {"block_id": "b3", "kind": "callout", "text": "Enterprise retention hit 124% NRR", "priority": 3},
        ],
        "dependency_nodes": ["b1", "b2", "b3"],
        "dependency_edges": [["b1", "b2"], ["b2", "b3"]],
    }


def test_r30_f65_crud_idempotency_optimistic_lock_and_isolation(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer"))
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f65-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["block_count"] == 3
    assert len(body["render_targets"]) == 3
    assert body["cloudevent"]["specversion"] == "1.0"
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f65-idem-001"),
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
        json={"expected_version": 99, "title": "Stale Update"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "title": "Q4 Board Strategy Final", "status": "archived"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["status"] == "archived"

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "multi_format_reflow" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_r30_f65_dag_cycle_and_resilience_controls(client: TestClient) -> None:
    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["b1", "b2"], ["b2", "b1"]]
    resp = client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f65-cycle"))
    assert resp.status_code == 400

    for _ in range(5):
        f65_mod.BREAKER.record_failure("tenant-cb")
    cb_resp = client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer"))
    assert cb_resp.status_code == 503

    f65_mod.LIMITER._state["tenant-rl"] = (0.0, f65_mod.time.monotonic())
    rl_resp = client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer"))
    assert rl_resp.status_code == 429
