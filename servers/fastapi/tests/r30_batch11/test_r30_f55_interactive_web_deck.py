"""Automated positive and negative regression tests for R30-F55 Interactive Web-Deck Runtime."""

from __future__ import annotations

import asyncio

import models.sql.r30_f55_interactive_web_deck  # noqa: F401
import pytest
from api.v2.r30_batch11.r30_f55_router import PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch11 import r30_f55_interactive_web_deck as f55_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f55_test.db'}"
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
    f55_mod.BREAKER._failures.clear()
    f55_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f55_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f55"),
        json={"deck_id": "d1", "title": "Viewer Blocked"},
    )
    assert res_forbidden.status_code == 403


def test_f55_crud_lcp_sla_idempotency_tenant_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "deck_id": "deck-roi-1",
        "title": "Enterprise ROI Deck",
        "widgets": [
            {"widget_type": "roi_calc", "label": "3-Yr ROI Calc", "config": {"currency": "USD"}},
            {"widget_type": "lead_form", "label": "Demo Request", "config": {"crm": "R26"}},
        ],
        "pptx_export_capture_png": True,
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f55-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["lcp_under_1200ms"] is True
    assert body["static_png_fallback_ready"] is True
    assert body["widget_count"] == 2
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f55_mod.EVENT_TYPE
    item_id = body["id"]

    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f55-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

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
        json={"expected_version": 1, "status": "archived"},
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["version"] == 2

    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.json()["cascade_deleted_widgets"] is True


def test_f55_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-55"),
        json={
            "deck_id": "d1",
            "title": "Cyclic Widgets",
            "dependency_nodes": ["w1", "w2"],
            "dependency_edges": [["w1", "w2"], ["w2", "w1"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f55_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f55_mod.LIMITER, "refill_per_sec", 0.01)
    f55_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-55", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
