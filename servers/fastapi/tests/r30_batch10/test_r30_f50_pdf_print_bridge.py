"""Automated positive and negative regression tests for R30-F50 Gotenberg PDF/UA-2 & CMYK Print Bridge."""

from __future__ import annotations

import asyncio

import models.sql.r30_f50_pdf_print_bridge  # noqa: F401
import pytest
from api.v2.r30_batch10.r30_f50_router import PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch10 import r30_f50_pdf_print_bridge as f50_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f50_test.db'}"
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
    f50_mod.BREAKER._failures.clear()
    f50_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f50_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f50"),
        json={"deck_id": "d1", "slide_count": 20},
    )
    assert res_forbidden.status_code == 403


def test_f50_crud_sla_fallback_idempotency_tenant_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "deck_id": "deck-board-q2",
        "slide_count": 20,
        "color_profile": "CMYK-FOGRA39",
        "pdf_standard": "PDF/UA-2",
        "r01_online": True,
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f50-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["render_latency_ms"] < 400.0
    assert body["zero_disk_streaming"] is True
    assert body["local_browser_fallback"] is False
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f50_mod.EVENT_TYPE
    item_id = body["id"]

    # Offline R01 triggers local browser print fallback
    res_fb = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f50-fb"),
        json={**payload, "r01_online": False},
    )
    assert res_fb.status_code == 201
    assert res_fb.json()["local_browser_fallback"] is True
    assert res_fb.json()["status"] == "fallback_browser_print"

    # Idempotency dedup -> 200
    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f50-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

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
    assert res_del.json()["cascade_deleted_audits"] is True


def test_f50_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-50"),
        json={
            "deck_id": "d1",
            "dependency_nodes": ["render", "preflight"],
            "dependency_edges": [["render", "preflight"], ["preflight", "render"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f50_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f50_mod.LIMITER, "refill_per_sec", 0.01)
    f50_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-50", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
