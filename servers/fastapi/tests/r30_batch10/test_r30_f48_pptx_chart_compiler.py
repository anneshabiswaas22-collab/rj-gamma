"""Automated positive and negative regression tests for R30-F48 PPTX Chart XML Compiler."""

from __future__ import annotations

import asyncio

import models.sql.r30_f48_pptx_chart_compiler  # noqa: F401
import pytest
from api.v2.r30_batch10.r30_f48_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch10 import r30_f48_pptx_chart_compiler as f48_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f48_test.db'}"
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
    f48_mod.BREAKER._failures.clear()
    f48_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f48_auth_and_rbac_enforcement(client: TestClient):
    res_unauth = client.get(PRIMARY_PREFIX)
    assert res_unauth.status_code == 401

    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-1"),
        json={"deck_id": "d1", "slide_id": "s1", "chart_type": "bar", "series": []},
    )
    assert res_forbidden.status_code == 403


def test_f48_native_compile_svg_fallback_idempotency_isolation_lock_and_delete(client: TestClient):
    bar_payload = {
        "deck_id": "deck-q1",
        "slide_id": "slide-03",
        "chart_type": "bar",
        "title": "Q1 Revenue & Margin",
        "series": [
            {
                "series_name": "R&D <Spend>",
                "categories": ["Q1 & Q2", "Q3"],
                "values": [12.5, 18.0],
            }
        ],
    }
    res1 = client.post(
        PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f48-bar"), json=bar_payload
    )
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["native_ooxml_editable"] is True
    assert body["svg_fallback_used"] is False
    assert "<c:chartSpace" in body["compiled_xml_snippet"]
    assert "<c:chart>" in body["compiled_xml_snippet"]
    assert "R&amp;D &lt;Spend&gt;" in body["compiled_xml_snippet"]
    assert "Q1 &amp; Q2" in body["compiled_xml_snippet"]
    assert len(body["chart_xml_sha256"]) == 64
    assert len(body["embedded_xlsx_sha256"]) == 64
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f48_mod.EVENT_TYPE
    item_id = body["id"]

    # Idempotency dedup returns 200 with same ID
    res_dup = client.post(
        PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f48-bar"), json=bar_payload
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # Mekko chart uses graceful SVG fallback
    mekko_payload = {
        "deck_id": "deck-q1",
        "slide_id": "slide-04",
        "chart_type": "mekko",
        "title": "Market Share",
        "series": [{"series_name": "Segment A", "categories": ["US"], "values": [42.0]}],
    }
    res_mekko = client.post(
        ALIAS_PREFIX, headers=_headers("tenant-a", idem="idem-f48-mekko"), json=mekko_payload
    )
    assert res_mekko.status_code == 201
    assert res_mekko.headers.get("Cache-Control") == "no-store"
    mbody = res_mekko.json()
    assert mbody["native_ooxml_editable"] is False
    assert mbody["svg_fallback_used"] is True
    assert "<svg" in mbody["compiled_xml_snippet"]

    # List & Get
    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 2

    res_get = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_get.status_code == 200
    assert res_get.headers.get("Cache-Control") == "no-store"
    assert res_get.json()["id"] == item_id

    # Cross-tenant isolation -> 404
    res_other = client.get(
        f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")
    )
    assert res_other.status_code == 404

    # Optimistic lock conflict -> 409
    res_conflict = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 99, "status": "archived"},
    )
    assert res_conflict.status_code == 409

    # Valid PATCH -> 200
    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "status": "archived"},
    )
    assert res_ok.status_code == 200
    assert res_ok.headers.get("Cache-Control") == "no-store"
    assert res_ok.json()["version"] == 2

    # Cascading DELETE -> 200
    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.headers.get("Cache-Control") == "no-store"
    assert res_del.json()["cascade_deleted_series"] is True


def test_f48_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    # Kahn's DAG cycle rejection -> 400
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-f48"),
        json={
            "deck_id": "d1",
            "slide_id": "s1",
            "chart_type": "bar",
            "dependency_nodes": ["a", "b"],
            "dependency_edges": [["a", "b"], ["b", "a"]],
        },
    )
    assert res_cyc.status_code == 400

    # SSE stream
    res_sse = client.get(
        f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer")
    )
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    # Rate limit -> 429
    monkeypatch.setattr(f48_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f48_mod.LIMITER, "refill_per_sec", 0.01)
    f48_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
