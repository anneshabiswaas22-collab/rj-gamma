"""Comprehensive positive & negative regression tests for R30-F22 (R11 CRDT Multiplayer Co-Editing & Presence)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch5.r30_f22_router import API_V2_R30_F22_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch5.r30_f22_crdt_presence import (
    CONVERGENCE_SLA_MS,
    EVENT_TYPE,
    F22_CIRCUIT_BREAKER,
    F22_RATE_LIMITER,
    PRESENCE_REGISTRY,
    SCHEMA_VERSION,
    merge_lww_ops,
    should_apply_lww,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f22_crdt_presence import (  # noqa: F401
    RjGammaCrdtOpF22,
    RjGammaCrdtSessionF22,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r11-crdt-multiplayer-co-editing-presence"


@pytest.fixture()
def f22_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f22-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f22-auth-secret-0123456789abcdef")
    F22_RATE_LIMITER.reset()
    F22_CIRCUIT_BREAKER.reset()
    PRESENCE_REGISTRY.reset()

    db_path = tmp_path / "f22_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F22_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(
    tenant_id: str,
    role: str = "editor",
    actor_id: str | None = None,
    idem: str | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=actor_id or f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f22_lww_merge_engine_determinism() -> None:
    assert should_apply_lww(incoming_ts=5, incoming_actor="a", current_ts=4, current_actor="z") is True
    assert should_apply_lww(incoming_ts=4, incoming_actor="z", current_ts=5, current_actor="a") is False
    assert should_apply_lww(incoming_ts=5, incoming_actor="peer-b", current_ts=5, current_actor="peer-a") is True
    assert should_apply_lww(incoming_ts=5, incoming_actor="peer-a", current_ts=5, current_actor="peer-b") is False

    ops_forward = [
        {"field_path": "title", "lamport_ts": 2, "actor_id": "actor-a", "value": "Alpha"},
        {"field_path": "title", "lamport_ts": 2, "actor_id": "actor-b", "value": "Beta"},
        {"field_path": "subtitle", "lamport_ts": 3, "actor_id": "actor-a", "value": "Sub"},
    ]
    ops_reverse = list(reversed(ops_forward))

    state_f, regs_f, clock_f = merge_lww_ops(ops_forward)
    state_r, regs_r, clock_r = merge_lww_ops(ops_reverse)

    assert state_f == state_r == {"title": "Beta", "subtitle": "Sub"}
    assert regs_f == regs_r
    assert clock_f == clock_r == 3


def test_f22_auth_rbac_and_missing_idempotency(f22_client: TestClient) -> None:
    res = f22_client.post(BASE_URL, json={"document_id": "doc-1"})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer = f22_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="i1"),
        json={"document_id": "doc-1"},
    )
    assert viewer.status_code == 403

    missing_idem = f22_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"document_id": "doc-1"},
    )
    assert missing_idem.status_code == 400


def test_f22_idempotency_lww_apply_op_presence_and_sla(f22_client: TestClient) -> None:
    payload = {
        "document_id": "deck-42",
        "initial_state": {"slides.0.title": "Initial"},
    }
    headers = _auth_headers("tenant-a", role="editor", actor_id="peer-a", idem="idem-f22-001")

    created = f22_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["checksum_valid"] is True
    assert body["convergence_sla_ms"] == CONVERGENCE_SLA_MS
    assert body["convergence_sla_ok"] is True
    session_id = body["session_id"]

    replay = f22_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f22_client.post(BASE_URL, headers=headers, json={**payload, "document_id": "deck-99"})
    assert conflict.status_code == 409

    # Apply op from peer-a at lamport_ts=10
    op_a = f22_client.post(
        f"{BASE_URL}/{session_id}/apply-op",
        headers=_auth_headers("tenant-a", role="editor", actor_id="peer-a"),
        json={
            "field_path": "slides.0.title",
            "value": "From A",
            "lamport_ts": 10,
            "presence": {"cursor_path": "slides.0.title", "selection_start": 0, "selection_end": 6},
        },
    )
    assert op_a.status_code == 200
    assert op_a.json()["op"]["applied"] is True
    assert op_a.json()["state"]["slides.0.title"] == "From A"
    assert op_a.json()["lamport_clock"] == 10
    assert op_a.json()["convergence_sla_ok"] is True
    assert "peer-a" in op_a.json()["presence"]

    # Stale op at lamport_ts=5 loses to lamport_ts=10
    op_stale = f22_client.post(
        f"{BASE_URL}/{session_id}/apply-op",
        headers=_auth_headers("tenant-a", role="editor", actor_id="peer-z"),
        json={"field_path": "slides.0.title", "value": "Stale Z", "lamport_ts": 5},
    )
    assert op_stale.status_code == 200
    assert op_stale.json()["op"]["applied"] is False
    assert op_stale.json()["state"]["slides.0.title"] == "From A"
    assert op_stale.json()["lamport_clock"] == 10

    # Equal lamport_ts=10 tie broken by lexicographical actor_id ("peer-b" > "peer-a")
    op_tie = f22_client.post(
        f"{BASE_URL}/{session_id}/apply-op",
        headers=_auth_headers("tenant-a", role="editor", actor_id="peer-b"),
        json={
            "field_path": "slides.0.title",
            "value": "From B Tie-Win",
            "lamport_ts": 10,
            "presence": {"cursor_path": "slides.0.body", "selection_start": 2, "selection_end": 8},
        },
    )
    assert op_tie.status_code == 200
    assert op_tie.json()["op"]["applied"] is True
    assert op_tie.json()["op"]["winner_actor_id"] == "peer-b"
    assert op_tie.json()["state"]["slides.0.title"] == "From B Tie-Win"
    assert op_tie.json()["op_count"] == 3
    assert set(op_tie.json()["presence"].keys()) == {"peer-a", "peer-b"}


def test_f22_lifecycle_idor_optimistic_lock_sse_delete_and_rate_limit(f22_client: TestClient) -> None:
    created = f22_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f22-life"),
        json={"document_id": "deck-life"},
    )
    assert created.status_code == 201
    session_id = created.json()["session_id"]

    # Cross-tenant isolation (IDOR)
    assert (
        f22_client.get(f"{BASE_URL}/{session_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code
        == 404
    )

    # Optimistic locking mismatch
    assert (
        f22_client.patch(
            f"{BASE_URL}/{session_id}",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 99, "status": "LOCKED"},
        ).status_code
        == 409
    )

    # Valid patch with presence update
    patched = f22_client.patch(
        f"{BASE_URL}/{session_id}",
        headers=_auth_headers("tenant-a", role="editor", actor_id="peer-m"),
        json={
            "expected_version": 1,
            "status": "LOCKED",
            "presence": {"cursor_path": "slides.1.title", "selection_start": 0, "selection_end": 4},
        },
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["status"] == "LOCKED"
    assert patched.json()["checksum_valid"] is True

    # Applying op to locked session fails closed with 409
    locked_op = f22_client.post(
        f"{BASE_URL}/{session_id}/apply-op",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"field_path": "slides.1.title", "value": "Blocked"},
    )
    assert locked_op.status_code == 409

    # SSE stream contains CloudEvent type
    sse = f22_client.get(
        f"{BASE_URL}/{session_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert EVENT_TYPE in sse.text

    # Delete requires admin role
    assert (
        f22_client.delete(f"{BASE_URL}/{session_id}", headers=_auth_headers("tenant-a", role="editor")).status_code
        == 403
    )
    deleted = f22_client.delete(
        f"{BASE_URL}/{session_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert deleted.json()["op_log_preserved"] is True

    # Rate limit enforcement
    F22_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f22_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={"document_id": "deck-rl"},
    )
    assert rl.status_code == 429
