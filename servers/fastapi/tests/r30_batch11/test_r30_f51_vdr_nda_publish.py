"""Automated positive and negative regression tests for R30-F51 R35 Papermark 1-Click VDR & NDA Publish."""

from __future__ import annotations

import asyncio

import models.sql.r30_f51_vdr_nda_publish  # noqa: F401
import pytest
from api.v2.r30_batch11.r30_f51_router import PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch11 import r30_f51_vdr_nda_publish as f51_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f51_test.db'}"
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
    f51_mod.BREAKER._failures.clear()
    f51_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f51_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f51"),
        json={
            "deck_id": "d1",
            "vdr_room_name": "Investor Room",
            "recipient_email": "lp@example.com",
        },
    )
    assert res_forbidden.status_code == 403


def test_f51_crud_sla_fallback_idempotency_tenant_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "deck_id": "deck-series-b",
        "vdr_room_name": "Series B Data Room",
        "recipient_email": "partner@vc-example.com",
        "nda_required": True,
        "dynamic_watermark_enabled": True,
        "r35_online": True,
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f51-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["publish_latency_ms"] < 2000.0
    assert body["nda_required"] is True
    assert body["dynamic_watermark_enabled"] is True
    assert body["fallback_r01_pdf"] is False
    assert body["status"] == "published"
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f51_mod.EVENT_TYPE
    item_id = body["id"]

    # Offline R35 triggers R01 PDF fallback
    res_fb = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f51-fb"),
        json={**payload, "r35_online": False},
    )
    assert res_fb.status_code == 201
    assert res_fb.json()["fallback_r01_pdf"] is True
    assert res_fb.json()["status"] == "fallback_r01_pdf"

    # Idempotency dedup -> 200
    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f51-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # List & Get -> 200
    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 2

    res_get = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_get.status_code == 200
    assert res_get.headers.get("Cache-Control") == "no-store"
    assert res_get.json()["id"] == item_id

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
    assert res_del.json()["cascade_deleted_access_logs"] is True


def test_f51_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-51"),
        json={
            "deck_id": "d1",
            "vdr_room_name": "Cycle Room",
            "recipient_email": "lp@example.com",
            "dependency_nodes": ["watermark", "publish"],
            "dependency_edges": [["watermark", "publish"], ["publish", "watermark"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f51_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f51_mod.LIMITER, "refill_per_sec", 0.01)
    f51_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-51", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
