"""Automated positive and negative regression tests for R30-F45 Zero-Overflow Layout Engine."""

from __future__ import annotations

import models.sql.r30_f45_layout_engine  # noqa: F401
import pytest
from api.v2.r30_batch9.r30_f45_router import PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch9 import r30_f45_layout_engine as f45_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f45_test.db'}"
    engine = create_async_engine(db_url)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(router)

    async def _override_session():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override_session

    import asyncio

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())
    f45_mod.BREAKER._failures.clear()
    f45_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f45_auth_and_rbac_enforcement(client: TestClient):
    res_unauth = client.get(PRIMARY_PREFIX)
    assert res_unauth.status_code == 401

    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-1"),
        json={"deck_id": "d1", "slide_id": "s1", "boxes": []},
    )
    assert res_forbidden.status_code == 403


def test_f45_crud_overflow_split_idempotency_tenant_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "deck_id": "deck-q1",
        "slide_id": "slide-02",
        "canvas_width_px": 1920,
        "canvas_height_px": 1080,
        "boxes": [
            {
                "box_id": "dense-tbl",
                "kind": "table",
                "x": 100,
                "y": 120,
                "width": 1900,
                "height": 800,
                "text_chars": 9000,
                "table_rows": 25,
            }
        ],
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f45-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["overflow_detected"] is True
    assert body["overflow_pct"] == 0.0
    assert body["auto_tighten_applied"] is True
    assert body["auto_split_slides"] == 3
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f45_mod.EVENT_TYPE
    item_id = body["id"]

    # Idempotency dedup returns 200 with same ID
    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f45-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # Cross-tenant isolation -> 404
    res_other = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer"))
    assert res_other.status_code == 404

    # Optimistic lock conflict -> 409
    res_conflict = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 99, "status": "archived"},
    )
    assert res_conflict.status_code == 409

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
    assert res_del.json()["cascade_deleted_runs"] is True


def test_f45_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    # Kahn's DAG cycle rejection -> 400
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc"),
        json={
            "deck_id": "d1",
            "slide_id": "s1",
            "dependency_nodes": ["a", "b"],
            "dependency_edges": [["a", "b"], ["b", "a"]],
        },
    )
    assert res_cyc.status_code == 400

    # SSE stream
    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    # Rate limit -> 429
    monkeypatch.setattr(f45_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f45_mod.LIMITER, "refill_per_sec", 0.01)
    f45_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
