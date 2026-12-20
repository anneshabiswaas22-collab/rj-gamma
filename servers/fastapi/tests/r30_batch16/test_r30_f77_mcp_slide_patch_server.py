"""Automated positive and negative regression tests for R30-F77 MCP Slide-Patch Server."""

from __future__ import annotations

import asyncio

import models.sql.r30_f77_mcp_slide_patch_server  # noqa: F401
import pytest
from api.v2.r30_batch16.r30_f77_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch16 import r30_f77_mcp_slide_patch_server as f77_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f77.db"
    engine = create_async_engine(db_url, echo=False)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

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
    f77_mod.BREAKER._failures.clear()
    f77_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(
    tenant: str = "tenant-a", role: str = "editor", idem: str | None = None
) -> dict[str, str]:
    token = issue_signed_bearer_token(tenant_id=tenant, actor_id="actor-1", roles=[role])
    hdrs = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
    if idem:
        hdrs["Idempotency-Key"] = idem
    return hdrs


def _sample_payload() -> dict:
    return {
        "deck_id": "deck-q4-board-001",
        "transport_mode": "stdio",
        "oauth_scope": "deck:read deck:write",
        "agent_client_id": "mcp-agent-claude",
        "patch_ops": [
            {"op": "replace", "slide_index": 0, "path": "/title", "value": "Board Overview"},
            {"op": "update_style", "slide_index": 2, "path": "/theme", "value": "dark"},
        ],
        "latency_ms": 14.5,
        "status": "applied",
        "dependency_nodes": ["snapshot", "patch", "verify"],
        "dependency_edges": [["snapshot", "patch"], ["patch", "verify"]],
    }


def test_r30_f77_crud_idempotency_optimistic_lock_and_isolation(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(
        PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer")
    )
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f77-idem-001"),
    )
    assert create_resp.status_code == 201
    assert create_resp.headers.get("cache-control") == "no-store"
    body = create_resp.json()
    assert body["signature_valid"] is True
    assert body["patch_ops_count"] == 2
    assert len(body["snapshots"]) == 2
    assert body["snapshots"][0]["is_undo_checkpoint"] is True
    assert body["cloudevent"]["specversion"] == "1.0"
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f77-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(
        f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(tenant="tenant-b", role="viewer")
    )
    assert cross_tenant.status_code == 404

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "status": "rolled_back"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "status": "rolled_back", "transport_mode": "sse"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["status"] == "rolled_back"
    assert updated.json()["transport_mode"] == "sse"
    assert updated.json()["signature_valid"] is True

    sse = client.get(f"{ALIAS_PREFIX}/events", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "mcp_slide_patch_server" in sse.text

    sse_stream = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse_stream.status_code == 200
    assert "mcp_slide_patch_server" in sse_stream.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_delete = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert after_delete.status_code == 404


def test_r30_f77_validation_cycle_and_resilience_controls(client: TestClient) -> None:
    bad_transport = _sample_payload()
    bad_transport["transport_mode"] = "websocket"
    assert (
        client.post(
            PRIMARY_PREFIX, json=bad_transport, headers=_headers(idem="f77-bad-transport")
        ).status_code
        == 400
    )

    missing_scope = _sample_payload()
    missing_scope["oauth_scope"] = "deck:read"
    assert (
        client.post(
            PRIMARY_PREFIX, json=missing_scope, headers=_headers(idem="f77-bad-scope")
        ).status_code
        == 400
    )

    bad_op = _sample_payload()
    bad_op["patch_ops"] = [{"op": "drop_table", "slide_index": 0}]
    assert (
        client.post(PRIMARY_PREFIX, json=bad_op, headers=_headers(idem="f77-bad-op")).status_code
        == 400
    )

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["snapshot", "patch"], ["patch", "snapshot"]]
    assert (
        client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f77-cycle")).status_code
        == 400
    )

    for _ in range(5):
        f77_mod.BREAKER.record_failure("tenant-cb")
    assert (
        client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")).status_code
        == 503
    )

    f77_mod.LIMITER._state["tenant-rl"] = (0.0, f77_mod.time.monotonic())
    assert (
        client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")).status_code
        == 429
    )
