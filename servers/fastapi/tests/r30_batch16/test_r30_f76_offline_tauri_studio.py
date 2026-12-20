"""Automated positive and negative regression tests for R30-F76 Offline Tauri Studio."""

from __future__ import annotations

import asyncio
import base64

import models.sql.r30_f76_offline_tauri_studio  # noqa: F401
import pytest
from api.v2.r30_batch16.r30_f76_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch16 import r30_f76_offline_tauri_studio as f76_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f76_offline_tauri_studio import OfflineCrdtMergeF76
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select


@pytest.fixture()
def test_env(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f76.db"
    engine = create_async_engine(db_url, echo=False)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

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
    f76_mod.BREAKER._failures.clear()
    f76_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc, session_factory
    asyncio.run(engine.dispose())


@pytest.fixture()
def client(test_env):
    return test_env[0]


def _headers(
    tenant: str = "tenant-a",
    role: str = "editor",
    idem: str | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(tenant_id=tenant, actor_id="actor-1", roles=[role])
    hdrs = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
    if idem:
        hdrs["Idempotency-Key"] = idem
    return hdrs


def _sample_payload() -> dict:
    return {
        "deck_id": "deck-offline-42",
        "device_id": "macbook-pro-tauri-01",
        "tauri_app_version": "2.1.0",
        "local_ollama_model": "llama3.1:8b",
        "offline_pptx_bytes_b64": base64.b64encode(b"offline-pptx-binary").decode(),
        "crdt_vector_clock": {"macbook-pro-tauri-01": 3, "desktop-win-02": 1},
        "sync_state": "offline_editing",
        "conflict_strategy": "lww",
        "dependency_nodes": ["snapshot", "merge", "upload"],
        "dependency_edges": [["snapshot", "merge"], ["merge", "upload"]],
    }


def test_r30_f76_crud_idempotency_optimistic_lock_and_cascade(test_env) -> None:
    client, session_factory = test_env

    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(role="viewer"),
    )
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f76-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["signature_valid"] is True
    assert len(body["offline_pptx_sha256"]) == 64
    assert len(body["crdt_merges"]) == 1
    assert body["crdt_merges"][0]["conflict_strategy"] == "lww"
    assert body["cloudevent"]["specversion"] == "1.0"
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f76-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers(tenant="tenant-b", role="viewer"),
    )
    assert cross_tenant.status_code == 404

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "sync_state": "synced"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={
            "expected_version": 1,
            "sync_state": "conflict_resolved",
            "crdt_merges": [
                {
                    "slide_index": 2,
                    "conflict_strategy": "manual_keep_local",
                    "merged_content": "resolved slide 2",
                }
            ],
        },
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["sync_state"] == "conflict_resolved"
    assert updated.json()["signature_valid"] is True
    assert len(updated.json()["crdt_merges"]) == 2

    sse = client.get(f"{ALIAS_PREFIX}/events", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "offline_tauri_studio" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_delete = client.get(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers(role="viewer"),
    )
    assert after_delete.status_code == 404

    async def _count_children() -> int:
        async with session_factory() as sess:
            rows = (
                await sess.execute(
                    select(OfflineCrdtMergeF76).where(
                        OfflineCrdtMergeF76.session_id == item_id
                    )
                )
            ).scalars().all()
            return len(rows)

    assert asyncio.run(_count_children()) == 0


def test_r30_f76_validation_cycle_and_resilience_controls(client: TestClient) -> None:
    empty_device = _sample_payload()
    empty_device["device_id"] = "   "
    assert (
        client.post(
            PRIMARY_PREFIX,
            json=empty_device,
            headers=_headers(idem="f76-empty-dev"),
        ).status_code
        == 400
    )

    bad_strategy = _sample_payload()
    bad_strategy["conflict_strategy"] = "invalid_merge_mode"
    assert (
        client.post(
            PRIMARY_PREFIX,
            json=bad_strategy,
            headers=_headers(idem="f76-bad-strat"),
        ).status_code
        == 400
    )

    bad_sync_state = _sample_payload()
    bad_sync_state["sync_state"] = "unknown_state"
    assert (
        client.post(
            PRIMARY_PREFIX,
            json=bad_sync_state,
            headers=_headers(idem="f76-bad-sync"),
        ).status_code
        == 400
    )

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["snapshot", "merge"], ["merge", "snapshot"]]
    assert (
        client.post(
            PRIMARY_PREFIX,
            json=cyclic,
            headers=_headers(idem="f76-cycle"),
        ).status_code
        == 400
    )

    for _ in range(5):
        f76_mod.BREAKER.record_failure("tenant-cb")
    assert (
        client.get(
            PRIMARY_PREFIX,
            headers=_headers(tenant="tenant-cb", role="viewer"),
        ).status_code
        == 503
    )

    f76_mod.LIMITER._state["tenant-rl"] = (0.0, f76_mod.time.monotonic())
    assert (
        client.get(
            PRIMARY_PREFIX,
            headers=_headers(tenant="tenant-rl", role="viewer"),
        ).status_code
        == 429
    )
