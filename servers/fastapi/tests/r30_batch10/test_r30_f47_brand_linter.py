"""Automated positive and negative regression tests for R30-F47 Brand-Guardrail Linter."""

from __future__ import annotations

import asyncio

import models.sql.r30_f47_brand_linter  # noqa: F401
import pytest
from api.v2.r30_batch10.r30_f47_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch10 import r30_f47_brand_linter as f47_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f47_test.db'}"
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
    f47_mod.BREAKER._failures.clear()
    f47_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f47_auth_and_rbac_enforcement(client: TestClient):
    res_unauth = client.get(PRIMARY_PREFIX)
    assert res_unauth.status_code == 401

    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-1"),
        json={"deck_id": "d1", "dtcg_tokens": {}, "observations": []},
    )
    assert res_forbidden.status_code == 403


def test_f47_crud_drift_autofix_allowlist_idempotency_isolation_and_lock(client: TestClient):
    payload = {
        "deck_id": "deck-q2-brand",
        "dtcg_tokens": {
            "color": {"brand": {"primary": {"$value": "#1A2B3C"}}},
            "font.family.display": "Inter",
            "spacing.card.pad": "24px",
            "color.accent.legal": "#333333",
        },
        "allowlist": ["color.accent.legal"],
        "observations": [
            {
                "slide_id": "slide-01",
                "token_path": "color.brand.primary",
                "found_value": "#FF0000",
            },
            {
                "slide_id": "slide-02",
                "token_path": "font.family.display",
                "found_value": "Comic Sans",
            },
            {
                "slide_id": "slide-03",
                "token_path": "spacing.card.pad",
                "found_value": "99px",
            },
            {
                "slide_id": "slide-04",
                "token_path": "color.accent.legal",
                "found_value": "#999999",
            },
        ],
        "auto_fix": True,
    }
    res1 = client.post(
        PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f47-1"), json=payload
    )
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["drift_count_before"] == 3
    assert body["drift_count_after"] == 0
    assert body["auto_fix_applied"] is True
    assert body["token_fix_pct"] == 100.0
    assert body["status"] == "auto_fixed"
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f47_mod.EVENT_TYPE
    findings = body["findings"]
    assert len(findings) == 4
    allowlisted = [f for f in findings if f["allowlisted"]]
    fixed = [f for f in findings if f["fixed"]]
    assert len(allowlisted) == 1
    assert allowlisted[0]["token_path"] == "color.accent.legal"
    assert len(fixed) == 3
    item_id = body["id"]

    # Idempotency dedup returns 200 with same ID
    res_dup = client.post(
        PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f47-1"), json=payload
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # List and Get (including alias prefix)
    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 1

    res_get = client.get(f"{ALIAS_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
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

    # Valid update -> 200
    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "status": "archived"},
    )
    assert res_ok.status_code == 200
    assert res_ok.headers.get("Cache-Control") == "no-store"
    assert res_ok.json()["version"] == 2

    # Cascading delete -> 200
    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.headers.get("Cache-Control") == "no-store"
    assert res_del.json()["cascade_deleted_findings"] is True

    # Confirm deleted -> 404
    res_gone = client.get(
        f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer")
    )
    assert res_gone.status_code == 404


def test_f47_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    # Kahn's DAG cycle rejection -> 400
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc"),
        json={
            "deck_id": "d1",
            "dtcg_tokens": {},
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
    assert f47_mod.EVENT_TYPE in res_sse.text

    # Rate limit -> 429
    monkeypatch.setattr(f47_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f47_mod.LIMITER, "refill_per_sec", 0.01)
    f47_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
