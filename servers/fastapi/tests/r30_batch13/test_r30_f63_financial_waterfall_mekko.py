"""Automated positive and negative regression tests for R30-F63 Financial Waterfall & Mekko."""

from __future__ import annotations

import asyncio

import models.sql.r30_f63_financial_waterfall_mekko  # noqa: F401
import pytest
from api.v2.r30_batch13.r30_f63_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch13 import r30_f63_financial_waterfall_mekko as f63_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f63_financial_waterfall_mekko import VarianceCalloutItemF63
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select


@pytest.fixture()
def test_env(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f63_test.db'}"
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
    f63_mod.BREAKER._failures.clear()
    f63_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc, session_factory
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f63_auth_and_rbac_enforcement(test_env):
    client, _ = test_env
    assert client.get(PRIMARY_PREFIX).status_code == 401
    assert client.get(ALIAS_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f63"),
        json={
            "deck_id": "d1",
            "series": [{"label": "Base", "value": 100.0}],
        },
    )
    assert res_forbidden.status_code == 403


def test_f63_crud_waterfall_math_hmac_idempotency_isolation_lock_and_cascade(test_env):
    client, session_factory = test_env
    payload = {
        "deck_id": "deck-fin-q4",
        "slide_index": 3,
        "chart_type": "waterfall",
        "currency_code": "usd",
        "series": [
            {"label": "FY25 Base", "value": 1000.0},
            {"label": "Expansion", "value": 250.0},
            {"label": "Churn", "value": -50.0},
        ],
        "dependency_nodes": ["rev_base", "expansion", "churn", "rev_end"],
        "dependency_edges": [
            ["rev_base", "rev_end"],
            ["expansion", "rev_end"],
            ["churn", "rev_end"],
        ],
    }
    res1 = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f63-1"),
        json=payload,
    )
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["currency_code"] == "USD"
    assert body["computed_total_value"] == 1200.0
    assert body["hmac_valid"] is True
    assert "<c:chart" in body["chart_xml_snippet"]
    assert body["cloudevent"]["type"] == f63_mod.EVENT_TYPE
    assert len(body["variance_callouts"]) == 3
    directions = {c["label"]: c["direction"] for c in body["variance_callouts"]}
    assert directions["Expansion"] == "favorable"
    assert directions["Churn"] == "unfavorable"
    item_id = body["id"]

    # Idempotency replay
    res_dup = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f63-1"),
        json=payload,
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # Alias route read
    res_alias = client.get(f"{ALIAS_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_alias.status_code == 200
    assert res_alias.headers.get("Cache-Control") == "no-store"
    assert res_alias.json()["id"] == item_id

    # Tenant isolation
    assert (
        client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")).status_code
        == 404
    )

    # Optimistic lock conflict
    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "archived"},
        ).status_code
        == 409
    )

    # Valid update
    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "status": "archived"},
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["version"] == 2
    assert res_ok.json()["hmac_valid"] is True

    # Cascading delete
    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.json()["cascade_deleted_callouts"] is True

    async def _count_children() -> int:
        async with session_factory() as s:
            rows = (
                await s.execute(
                    select(VarianceCalloutItemF63).where(
                        VarianceCalloutItemF63.chart_model_id == item_id
                    )
                )
            ).scalars().all()
            return len(rows)

    assert asyncio.run(_count_children()) == 0


def test_f63_marimekko_and_validation_errors(test_env):
    client, _ = test_env
    res_mekko = client.post(
        ALIAS_PREFIX,
        headers=_headers("tenant-m", idem="idem-mekko-1"),
        json={
            "deck_id": "deck-mkt",
            "chart_type": "marimekko",
            "currency_code": "EUR",
            "series": [
                {"label": "EMEA", "value": 60.0, "weight": 2.0},
                {"label": "AMER", "value": 40.0, "weight": 2.0},
            ],
        },
    )
    assert res_mekko.status_code == 201
    m_body = res_mekko.json()
    assert m_body["computed_total_value"] == 100.0
    assert m_body["series"][0]["share_pct"] == 60.0
    assert m_body["series"][0]["width_pct"] == 50.0
    assert "<c:bar3DChart>" in m_body["chart_xml_snippet"]

    # Empty series rejected with 400
    res_empty = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-m", idem="idem-empty-1"),
        json={"deck_id": "d1", "series": []},
    )
    assert res_empty.status_code == 400

    # DAG cycle rejected with 400
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-m", idem="idem-cyc-63"),
        json={
            "deck_id": "d1",
            "series": [{"label": "A", "value": 10.0}],
            "dependency_nodes": ["n1", "n2"],
            "dependency_edges": [["n1", "n2"], ["n2", "n1"]],
        },
    )
    assert res_cyc.status_code == 400

    # Direct HMAC tamper check
    assert (
        f63_mod.verify_integrity_hmac(
            "tenant-m", "idem-mekko-1", "compiled", m_body["source_workbook_sha256"],
            m_body["series_payload_json"], m_body["integrity_hmac"],
        )
        is True
    )
    assert (
        f63_mod.verify_integrity_hmac(
            "tenant-m", "idem-mekko-1", "tampered", m_body["source_workbook_sha256"],
            m_body["series_payload_json"], m_body["integrity_hmac"],
        )
        is False
    )


def test_f63_circuit_breaker_rate_limit_and_sse(test_env, monkeypatch):
    client, _ = test_env

    # SSE stream on both primary and alias prefixes
    for prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
        res_sse = client.get(f"{prefix}/events", headers=_headers("tenant-sse", role="viewer"))
        assert res_sse.status_code == 200
        assert "text/event-stream" in res_sse.headers["content-type"]
        assert res_sse.headers.get("Cache-Control") == "no-store"

    # Circuit breaker (5 failures -> 503)
    for _ in range(5):
        f63_mod.BREAKER.record_failure("tenant-cb-63")
    res_cb = client.get(PRIMARY_PREFIX, headers=_headers("tenant-cb-63", role="viewer"))
    assert res_cb.status_code == 503

    # Adaptive token-bucket rate limiter (429)
    monkeypatch.setattr(f63_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f63_mod.LIMITER, "refill_per_sec", 0.01)
    f63_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-63", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
