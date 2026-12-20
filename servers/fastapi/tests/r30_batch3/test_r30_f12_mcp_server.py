"""Comprehensive positive & negative regression tests for R30-F12 (Typed MCP Server & Tool-Schema Contract)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch3.r30_f12_router import API_V2_R30_F12_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch3.r30_f12_mcp_server import (
    EVENT_TYPE,
    F12_RATE_LIMITER,
    SCHEMA_VERSION,
    issue_capability_token,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f12_mcp_server import (
    RjGammaMcpToolInvocationF12,
    RjGammaMcpToolSchemaF12,
)
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/typed-mcp-server-tool-schema-contract"


@pytest.fixture()
def f12_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f12-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f12-auth-secret-0123456789abcdef")
    F12_RATE_LIMITER.reset()

    db_path = tmp_path / "f12_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F12_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client, session_maker
    asyncio.run(engine.dispose())


def _auth_headers(
    tenant_id: str,
    role: str = "editor",
    idem: str | None = None,
    cap_token: str | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    if cap_token is not None:
        headers["X-MCP-Capability-Token"] = cap_token
    return headers


def test_f12_auth_and_rbac_fail_closed(f12_env) -> None:
    client, _ = f12_env
    res = client.post(BASE_URL, json={"tool_name": "slides.read_outline", "parameters": {"deck_id": "d1"}})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    cap = issue_capability_token(tenant_id="tenant-a", actor_id="usr_a", scopes=["mcp:slides:read"])
    viewer_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="idem-v1", cap_token=cap),
        json={"tool_name": "slides.read_outline", "parameters": {"deck_id": "d1"}},
    )
    assert viewer_res.status_code == 403


def test_f12_strict_schema_validation_rejects_422(f12_env) -> None:
    client, _ = f12_env
    cap = issue_capability_token(tenant_id="tenant-a", actor_id="usr_a", scopes=["mcp:*"])
    headers = _auth_headers("tenant-a", role="editor", idem="idem-unknown", cap_token=cap)

    unknown = client.post(
        BASE_URL,
        headers=headers,
        json={
            "tool_name": "slides.read_outline",
            "parameters": {"deck_id": "d1", "unexpected": True},
        },
    )
    assert unknown.status_code == 422
    assert unknown.json()["code"] == "R30_SCHEMA_UNKNOWN_FIELD"

    missing = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-missing", cap_token=cap),
        json={"tool_name": "slides.read_outline", "parameters": {}},
    )
    assert missing.status_code == 422
    assert missing.json()["code"] == "R30_SCHEMA_MISSING_REQUIRED"

    wrong_type = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-type", cap_token=cap),
        json={"tool_name": "slides.export_pdf", "parameters": {"deck_id": "d1", "dpi": True}},
    )
    assert wrong_type.status_code == 422
    assert wrong_type.json()["code"] == "R30_SCHEMA_TYPE_MISMATCH"


def test_f12_capability_mismatch_and_missing_returns_403(f12_env) -> None:
    client, _ = f12_env
    missing_cap = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-nocap"),
        json={"tool_name": "slides.read_outline", "parameters": {"deck_id": "d1"}},
    )
    assert missing_cap.status_code == 403
    assert missing_cap.json()["code"] == "R30_CAPABILITY_TOKEN_MISSING"

    wrong_scope = issue_capability_token(
        tenant_id="tenant-a",
        actor_id="usr_a",
        scopes=["mcp:slides:read"],
    )
    denied = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-badscope", cap_token=wrong_scope),
        json={"tool_name": "workspace.delete_deck", "parameters": {"deck_id": "d1", "reason": "cleanup"}},
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "R30_CAPABILITY_SCOPE_DENIED"


def test_f12_idempotency_overhead_and_hmac_seal(f12_env) -> None:
    client, _ = f12_env
    cap = issue_capability_token(
        tenant_id="tenant-a",
        actor_id="usr_a",
        scopes=["mcp:slides:read"],
    )
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f12-001", cap_token=cap)
    payload = {"tool_name": "slides.read_outline", "parameters": {"deck_id": "deck-42", "include_notes": True}}

    created = client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "EXECUTED"
    assert body["approval_state"] == "NOT_REQUIRED"
    assert body["checksum_valid"] is True
    assert body["policy_overhead_ms"] < 8.0
    assert body["sla_within_8ms_p99"] is True
    assert body["cloudevent"]["type"] == EVENT_TYPE

    replay = client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = client.post(
        BASE_URL,
        headers=headers,
        json={"tool_name": "slides.read_outline", "parameters": {"deck_id": "deck-99"}},
    )
    assert conflict.status_code == 409


def test_f12_hitl_approval_lifecycle_optimistic_lock_sse_idor_and_cascade_delete(f12_env) -> None:
    client, session_maker = f12_env
    cap = issue_capability_token(
        tenant_id="tenant-a",
        actor_id="usr_a",
        scopes=["mcp:workspace:delete"],
    )
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-hitl-1", cap_token=cap),
        json={
            "tool_name": "workspace.delete_deck",
            "parameters": {"deck_id": "deck-777", "reason": "Retention policy"},
        },
    )
    assert created.status_code == 201
    inv_id = created.json()["invocation_id"]
    assert created.json()["approval_state"] == "PENDING_APPROVAL"

    # Cross-tenant IDOR fails closed
    assert client.get(f"{BASE_URL}/{inv_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code == 404

    # Listing scoped to tenant
    listing = client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listing.status_code == 200
    assert listing.json()["count"] == 1

    # Optimistic lock conflict on PATCH
    bad_patch = client.patch(
        f"{BASE_URL}/{inv_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 99, "reviewer_note": "stale"},
    )
    assert bad_patch.status_code == 409

    ok_patch = client.patch(
        f"{BASE_URL}/{inv_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "reviewer_note": "Checked dependencies"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 2

    # Non-admin cannot approve
    assert (
        client.post(
            f"{BASE_URL}/{inv_id}/approve",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 2, "decision": "approve"},
        ).status_code
        == 403
    )

    # Cannot execute before approval
    assert (
        client.post(
            f"{BASE_URL}/{inv_id}/approve",
            headers=_auth_headers("tenant-a", role="admin"),
            json={"expected_version": 2, "decision": "execute"},
        ).status_code
        == 409
    )

    approved = client.post(
        f"{BASE_URL}/{inv_id}/approve",
        headers=_auth_headers("tenant-a", role="admin"),
        json={"expected_version": 2, "decision": "approve", "reviewer_note": "Approved"},
    )
    assert approved.status_code == 200
    assert approved.json()["approval_state"] == "APPROVED"
    assert approved.json()["version"] == 3

    executed = client.post(
        f"{BASE_URL}/{inv_id}/approve",
        headers=_auth_headers("tenant-a", role="admin"),
        json={"expected_version": 3, "decision": "execute"},
    )
    assert executed.status_code == 200
    assert executed.json()["approval_state"] == "EXECUTED"
    assert executed.json()["checksum_valid"] is True

    # SSE stream
    sse = client.get(f"{BASE_URL}/{inv_id}/stream", headers=_auth_headers("tenant-a", role="viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    # Delete requires admin and cascades to child schema snapshot
    assert client.delete(f"{BASE_URL}/{inv_id}", headers=_auth_headers("tenant-a", role="editor")).status_code == 403
    deleted = client.delete(f"{BASE_URL}/{inv_id}", headers=_auth_headers("tenant-a", role="admin"))
    assert deleted.status_code == 200
    assert deleted.json()["deleted_schema_snapshots"] == 1

    async def _assert_cascaded() -> tuple[int, int]:
        async with session_maker() as session:
            parents = (
                await session.execute(
                    select(RjGammaMcpToolInvocationF12).where(RjGammaMcpToolInvocationF12.id == inv_id)
                )
            ).scalars().all()
            children = (
                await session.execute(
                    select(RjGammaMcpToolSchemaF12).where(RjGammaMcpToolSchemaF12.invocation_id == inv_id)
                )
            ).scalars().all()
            return len(parents), len(children)

    assert asyncio.run(_assert_cascaded()) == (0, 0)


def test_f12_degraded_fallback_and_rate_limit(f12_env) -> None:
    client, _ = f12_env
    cap = issue_capability_token(tenant_id="tenant-a", actor_id="usr_a", scopes=["mcp:slides:read"])
    t0 = time.perf_counter()
    res = client.post(
        BASE_URL,
        headers={
            **_auth_headers("tenant-a", role="editor", idem="idem-degraded", cap_token=cap),
            "X-Simulate-Policy-Degradation": "true",
        },
        json={"tool_name": "slides.read_outline", "parameters": {"deck_id": "d1"}},
    )
    assert res.status_code == 201
    assert (time.perf_counter() - t0) * 1000.0 < 500.0
    assert res.json()["status"] == "DEGRADED_QUEUED"
    assert res.json()["degraded_fallback"] is True

    F12_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl_cap = issue_capability_token(tenant_id="tenant-rl", actor_id="usr_rl", scopes=["mcp:slides:read"])
    rl_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl", cap_token=rl_cap),
        json={"tool_name": "slides.read_outline", "parameters": {"deck_id": "d1"}},
    )
    assert rl_res.status_code == 429
    assert int(rl_res.headers["retry-after"]) >= 1
