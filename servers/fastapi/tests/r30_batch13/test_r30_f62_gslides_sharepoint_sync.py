"""Automated positive and negative regression tests for R30-F62 Live Sync."""

from __future__ import annotations

import asyncio

import models.sql.r30_f62_gslides_sharepoint_sync  # noqa: F401
import pytest
from api.v2.r30_batch13.r30_f62_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch13 import r30_f62_gslides_sharepoint_sync as f62_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f62_gslides_sharepoint_sync import ExternalSyncRevisionF62
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select


@pytest.fixture()
def test_env(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f62_test.db'}"
    engine = create_async_engine(db_url)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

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
    f62_mod.BREAKER._failures.clear()
    f62_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc, session_factory
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(
        tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role]
    )
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def _base_payload(**overrides) -> dict:
    payload = {
        "deck_id": "deck-sync-1",
        "provider": "google_slides",
        "external_file_id": "1AbCdEfGhIjKlMnOpQrStUvWxYz",
        "sync_direction": "bidirectional",
        "oauth_scopes": [
            "https://www.googleapis.com/auth/presentations",
            "https://www.googleapis.com/auth/drive.file",
        ],
        "oauth_token_hint": "oauth-scoped-token-sample-1234",
        "conflict_strategy": "last_write_wins",
        "changed_slide_ids": ["slide-2", "slide-1", "slide-2"],
    }
    payload.update(overrides)
    return payload


def test_f62_auth_and_rbac_enforcement(test_env):
    client, _ = test_env
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f62"),
        json=_base_payload(),
    )
    assert res_forbidden.status_code == 403


def test_f62_crud_alias_idempotency_isolation_lock_hmac_and_cascade(test_env):
    client, session_factory = test_env
    payload = _base_payload()

    res1 = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f62-1"),
        json=payload,
    )
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    item_id = body["id"]
    assert body["provider"] == "google_slides"
    assert body["signature_valid"] is True
    assert body["cloudevent"]["type"] == f62_mod.EVENT_TYPE
    assert len(body["revisions"]) == 1
    assert body["revisions"][0]["slides_changed_count"] == 2
    assert body["revisions"][0]["diff_summary"]["changed_slide_ids"] == [
        "slide-1",
        "slide-2",
    ]

    # Verify HMAC signature helper rejects tampered values
    assert f62_mod.verify_sync_signature(
        "tenant-a",
        "idem-f62-1",
        body["provider"],
        body["external_file_id"],
        body["status"],
        body["token_fingerprint_sha256"],
        body["sync_signature_hmac"],
    )
    assert not f62_mod.verify_sync_signature(
        "tenant-a",
        "idem-f62-1",
        body["provider"],
        "tampered-file-id",
        body["status"],
        body["token_fingerprint_sha256"],
        body["sync_signature_hmac"],
    )

    # Idempotency replay returns 200 and same ID
    res_dup = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f62-1"),
        json=payload,
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # Alias route returns the same record
    res_alias_get = client.get(
        f"{ALIAS_PREFIX}/{item_id}",
        headers=_headers("tenant-a", role="viewer"),
    )
    assert res_alias_get.status_code == 200
    assert res_alias_get.json()["id"] == item_id
    assert res_alias_get.headers.get("Cache-Control") == "no-store"

    res_alias_list = client.get(
        ALIAS_PREFIX,
        headers=_headers("tenant-a", role="viewer"),
    )
    assert res_alias_list.status_code == 200
    assert res_alias_list.json()["count"] == 1

    # Tenant isolation
    assert (
        client.get(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-b", role="viewer"),
        ).status_code
        == 404
    )

    # Optimistic lock conflict
    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "paused"},
        ).status_code
        == 409
    )

    # Valid update records a second revision and bumps version
    res_upd = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={
            "expected_version": 1,
            "status": "paused",
            "conflict_strategy": "manual_merge",
            "changed_slide_ids": ["slide-3"],
        },
    )
    assert res_upd.status_code == 200
    upd_body = res_upd.json()
    assert upd_body["version"] == 2
    assert upd_body["status"] == "paused"
    assert upd_body["signature_valid"] is True
    assert len(upd_body["revisions"]) == 2

    # Cascading delete removes parent and child revision rows
    res_del = client.delete(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
    )
    assert res_del.status_code == 200
    assert res_del.json()["cascade_deleted_revisions"] is True

    async def _count_revs() -> int:
        async with session_factory() as s:
            rows = (
                await s.execute(
                    select(ExternalSyncRevisionF62).where(
                        ExternalSyncRevisionF62.sync_link_id == item_id
                    )
                )
            ).scalars().all()
            return len(rows)

    assert asyncio.run(_count_revs()) == 0


def test_f62_oauth_wildcard_empty_scope_and_dag_cycle_rejected(test_env):
    client, _ = test_env

    # Empty scopes -> 400
    res_empty = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-empty-scope"),
        json=_base_payload(oauth_scopes=[]),
    )
    assert res_empty.status_code == 400

    # Wildcard scope -> 400
    res_wild = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-wild-scope"),
        json=_base_payload(oauth_scopes=["Files.*"]),
    )
    assert res_wild.status_code == 400

    # Cyclic DAG -> 400
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-62"),
        json=_base_payload(
            dependency_nodes=["s1", "s2"],
            dependency_edges=[["s1", "s2"], ["s2", "s1"]],
        ),
    )
    assert res_cyc.status_code == 400


def test_f62_circuit_breaker_rate_limit_and_sse(test_env, monkeypatch):
    client, _ = test_env

    # SSE stream on both primary and alias prefixes
    for prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
        res_sse = client.get(
            f"{prefix}/events",
            headers=_headers("tenant-a", role="viewer"),
        )
        assert res_sse.status_code == 200
        assert "text/event-stream" in res_sse.headers["content-type"]
        assert res_sse.headers.get("Cache-Control") == "no-store"

    # Circuit breaker (5 failures within 30s -> 503)
    for _ in range(5):
        f62_mod.BREAKER.record_failure("tenant-cb-62")
    res_cb = client.get(
        PRIMARY_PREFIX,
        headers=_headers("tenant-cb-62", role="viewer"),
    )
    assert res_cb.status_code == 503

    # Adaptive token-bucket rate limiter -> 429
    monkeypatch.setattr(f62_mod.LIMITER, "capacity", 4.0)
    monkeypatch.setattr(f62_mod.LIMITER, "refill_per_sec", 0.01)
    f62_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-62", role="viewer")).status_code
        for _ in range(6)
    ]
    assert 429 in codes
