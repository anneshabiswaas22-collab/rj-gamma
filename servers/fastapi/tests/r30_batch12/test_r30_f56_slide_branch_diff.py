"""Automated positive and negative regression tests for R30-F56 Slide-Level Branching & Visual Diff History."""

from __future__ import annotations

import asyncio

import models.sql.r30_f56_slide_branch_diff  # noqa: F401
import pytest
from api.v2.r30_batch12.r30_f56_router import PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch12 import r30_f56_slide_branch_diff as f56_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f56_test.db'}"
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
    f56_mod.BREAKER._failures.clear()
    f56_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f56_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f56"),
        json={"deck_id": "d1", "branch_name": "viewer-blocked"},
    )
    assert res_forbidden.status_code == 403


def test_f56_crud_ast_snapshots_idempotency_tenant_isolation_and_optimistic_lock(client: TestClient):
    payload = {
        "deck_id": "deck-q4-1",
        "branch_name": "feat/pricing-refresh",
        "base_ast": {"slides": [{"index": 0, "title": "Intro"}, {"index": 1, "title": "Old Pricing"}]},
        "head_ast": {
            "slides": [
                {"index": 0, "title": "Intro"},
                {"index": 1, "title": "New Pricing"},
                {"index": 2, "title": "Appendix"},
            ]
        },
        "diff_entries": [
            {"slide_index": 1, "change_type": "modified", "ast_patch": {"title": "New Pricing"}},
            {"slide_index": 2, "change_type": "added", "ast_patch": {"title": "Appendix"}},
        ],
    }
    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f56-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert len(body["base_snapshot_hash"]) == 64
    assert len(body["head_snapshot_hash"]) == 64
    assert body["base_snapshot_hash"] != body["head_snapshot_hash"]
    assert body["changed_slides_count"] == 2
    assert len(body["diff_entries"]) == 2
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == f56_mod.EVENT_TYPE
    item_id = body["id"]

    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f56-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    res_list = client.get(PRIMARY_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_list.status_code == 200
    assert res_list.headers.get("Cache-Control") == "no-store"
    assert res_list.json()["count"] == 1

    assert client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")).status_code == 404

    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "merged"},
        ).status_code
        == 409
    )

    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "status": "merged"},
    )
    assert res_ok.status_code == 200
    assert res_ok.headers.get("Cache-Control") == "no-store"
    assert res_ok.json()["status"] == "merged"
    assert res_ok.json()["version"] == 2

    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.headers.get("Cache-Control") == "no-store"
    assert res_del.json()["cascade_deleted_diff_entries"] is True


def test_f56_dag_cycle_rate_limit_and_sse(client: TestClient, monkeypatch):
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-56"),
        json={
            "deck_id": "d1",
            "branch_name": "cyclic-branch",
            "dependency_nodes": ["b1", "b2"],
            "dependency_edges": [["b1", "b2"], ["b2", "b1"]],
        },
    )
    assert res_cyc.status_code == 400

    res_sse = client.get(f"{PRIMARY_PREFIX}/events/stream", headers=_headers("tenant-a", role="viewer"))
    assert res_sse.status_code == 200
    assert "text/event-stream" in res_sse.headers["content-type"]
    assert res_sse.headers.get("Cache-Control") == "no-store"

    monkeypatch.setattr(f56_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f56_mod.LIMITER, "refill_per_sec", 0.01)
    f56_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-56", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes
