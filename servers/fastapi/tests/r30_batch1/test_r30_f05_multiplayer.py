"""Comprehensive positive and negative test suite for R30-F05 Multiplayer Co-Editing."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Iterator

import pytest
from api.v2.r30_batch1.r30_f05_router import API_V2_R30_F05_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch1.r30_f05_multiplayer import (
    EVENT_TYPE_V1,
    clear_degraded_tenants,
    disable_tenant_degraded_mode,
    enable_tenant_degraded_mode,
    ensure_f05_tables,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f05_multiplayer import RjGammaCoreF05AuditEntry, RjGammaCoreF05State
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

BASE_PATH = "/api/v2/rj_gamma/r11-multiplayer-live-deck-co-editing"


def _auth_headers(
    *,
    actor_id: str,
    tenant_id: str,
    roles: list[str],
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=actor_id,
        tenant_id=tenant_id,
        roles=roles,
    )
    headers = {"Authorization": f"Bearer {token}"}
    if extra:
        headers.update(extra)
    return headers


def _sample_spec(deck_id: str = "deck-alpha") -> dict[str, object]:
    return {
        "deck_id": deck_id,
        "policy_dag": [
            {"rule_id": "base_allow", "depends_on": [], "action": "allow"},
            {"rule_id": "slide_guard", "depends_on": ["base_allow"], "action": "lock_slide"},
        ],
        "crdt_ops": [
            {"op_id": "op-1", "slide": 1, "type": "insert_text", "value": "Quarterly Review"}
        ],
    }


@pytest.fixture()
def f05_harness() -> Iterator[tuple[TestClient, async_sessionmaker[AsyncSession]]]:
    clear_degraded_tenants()
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    asyncio.run(ensure_f05_tables(engine))

    app = FastAPI()
    app.include_router(API_V2_R30_F05_ROUTER, prefix="/api/v2")

    async def _override_get_async_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_get_async_session

    with TestClient(app) as client:
        yield client, session_factory

    clear_degraded_tenants()
    asyncio.run(engine.dispose())


def test_positive_lifecycle_create_replay_edit_verify_stream(
    f05_harness: tuple[TestClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, _ = f05_harness
    editor_headers = _auth_headers(
        actor_id="user-editor",
        tenant_id="tenant-a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-create-1"},
    )
    viewer_headers = _auth_headers(
        actor_id="user-viewer",
        tenant_id="tenant-a",
        roles=["viewer"],
    )

    # 1. Create (201)
    create_resp = client.post(BASE_PATH, json=_sample_spec(), headers=editor_headers)
    assert create_resp.status_code == 201
    created = create_resp.json()
    session_id = created["session_id"]
    assert created["tenant_id"] == "tenant-a"
    assert created["version"] == 1
    assert created["policy_order"] == ["base_allow", "slide_guard"]
    assert created["effective_actions"] == {
        "base_allow": "allow",
        "slide_guard": "lock_slide",
    }
    assert created["crdt_ops_count"] == 1
    assert len(created["audit_checksum"]) == 64
    assert len(created["signed_proof"]) == 64
    assert created["degraded_fallback_used"] is False
    assert created["latency_ms"] >= 0.0

    # 2. Idempotent replay (200)
    replay_resp = client.post(BASE_PATH, json=_sample_spec(), headers=editor_headers)
    assert replay_resp.status_code == 200
    replayed = replay_resp.json()
    assert replayed["session_id"] == session_id
    assert replayed["audit_checksum"] == created["audit_checksum"]

    # 3. Tenant list & get (viewer)
    list_resp = client.get(BASE_PATH, headers=viewer_headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["count"] == 1

    get_resp = client.get(f"{BASE_PATH}/{session_id}", headers=viewer_headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["session_id"] == session_id

    # 4. CRDT edit with optimistic lock
    edit_headers = _auth_headers(actor_id="user-editor", tenant_id="tenant-a", roles=["editor"])
    edit_resp = client.patch(
        f"{BASE_PATH}/{session_id}/edit",
        json={
            "expected_version": 1,
            "crdt_op": {"op_id": "op-2", "slide": 2, "type": "update_title", "value": "Roadmap"},
        },
        headers=edit_headers,
    )
    assert edit_resp.status_code == 200
    edited = edit_resp.json()
    assert edited["version"] == 2
    assert edited["crdt_ops_count"] == 2
    assert edited["audit_checksum"] != created["audit_checksum"]

    # 5. Audit chain verification
    verify_resp = client.get(f"{BASE_PATH}/{session_id}/verify", headers=viewer_headers)
    assert verify_resp.status_code == 200
    verified = verify_resp.json()
    assert verified["valid"] is True
    assert verified["signed_proof_valid"] is True
    assert verified["entries_checked"] == 2
    assert verified["failure_reason"] is None

    # 6. SSE stream
    stream_resp = client.get(f"{BASE_PATH}/{session_id}/stream", headers=viewer_headers)
    assert stream_resp.status_code == 200
    assert "text/event-stream" in stream_resp.headers["content-type"]
    body = stream_resp.text
    assert f"event: {EVENT_TYPE_V1}" in body
    data_lines = [line[6:] for line in body.splitlines() if line.startswith("data: ")]
    assert len(data_lines) == 1
    envelope = json.loads(data_lines[0])
    assert envelope["type"] == EVENT_TYPE_V1
    assert envelope["data"]["session_id"] == session_id
    assert envelope["data"]["version"] == 2


def test_per_tenant_degraded_fallback_isolated(
    f05_harness: tuple[TestClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, _ = f05_harness
    headers_a_editor = _auth_headers(
        actor_id="ed-a",
        tenant_id="tenant-a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-deg-a"},
    )
    headers_b_editor = _auth_headers(
        actor_id="ed-b",
        tenant_id="tenant-b",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-deg-b"},
    )

    resp_a = client.post(BASE_PATH, json=_sample_spec("deck-a"), headers=headers_a_editor)
    resp_b = client.post(BASE_PATH, json=_sample_spec("deck-b"), headers=headers_b_editor)
    assert resp_a.status_code == 201
    assert resp_b.status_code == 201
    sid_a = resp_a.json()["session_id"]
    sid_b = resp_b.json()["session_id"]

    enable_tenant_degraded_mode("tenant-a")
    try:
        viewer_a = _auth_headers(actor_id="vw-a", tenant_id="tenant-a", roles=["viewer"])
        viewer_b = _auth_headers(actor_id="vw-b", tenant_id="tenant-b", roles=["viewer"])

        get_a = client.get(f"{BASE_PATH}/{sid_a}", headers=viewer_a)
        assert get_a.status_code == 200
        body_a = get_a.json()
        assert body_a["degraded_fallback_used"] is True
        assert body_a["status"] == "degraded_readonly"
        assert body_a["latency_ms"] < 45.0

        # Writes for degraded tenant-a fail closed with 503
        edit_a = client.patch(
            f"{BASE_PATH}/{sid_a}/edit",
            json={"expected_version": 1, "crdt_op": {"op_id": "blocked"}},
            headers=headers_a_editor,
        )
        assert edit_a.status_code == 503
        assert edit_a.json()["code"] == "R30_DEGRADED_READONLY"

        # Tenant-b remains completely healthy and unaffected
        get_b = client.get(f"{BASE_PATH}/{sid_b}", headers=viewer_b)
        assert get_b.status_code == 200
        assert get_b.json()["degraded_fallback_used"] is False
        assert get_b.json()["status"] == "active"

        edit_b = client.patch(
            f"{BASE_PATH}/{sid_b}/edit",
            json={"expected_version": 1, "crdt_op": {"op_id": "ok-b"}},
            headers=headers_b_editor,
        )
        assert edit_b.status_code == 200
        assert edit_b.json()["version"] == 2
    finally:
        disable_tenant_degraded_mode("tenant-a")


def test_negative_auth_spoofed_headers_and_rbac(
    f05_harness: tuple[TestClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, _ = f05_harness

    # 401 on spoofed raw headers without verified Bearer token
    spoofed_headers = {
        "x-tenant-id": "tenant-a",
        "x-actor-id": "spoof-admin",
        "x-actor-roles": "admin,owner",
        "x-actor-permissions": "all",
        "Idempotency-Key": "idem-spoof",
    }
    assert client.get(BASE_PATH, headers=spoofed_headers).status_code == 401
    assert client.post(BASE_PATH, json=_sample_spec(), headers=spoofed_headers).status_code == 401

    # Create valid session under tenant-a
    editor_a = _auth_headers(
        actor_id="ed-a",
        tenant_id="tenant-a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-rbac-1"},
    )
    created = client.post(BASE_PATH, json=_sample_spec(), headers=editor_a)
    assert created.status_code == 201
    session_id = created.json()["session_id"]

    # 403 on x-tenant-id header mismatch
    mismatch_headers = _auth_headers(
        actor_id="vw-a",
        tenant_id="tenant-a",
        roles=["viewer"],
        extra={"x-tenant-id": "tenant-b"},
    )
    mismatch_resp = client.get(BASE_PATH, headers=mismatch_headers)
    assert mismatch_resp.status_code == 403
    assert mismatch_resp.json()["code"] == "TENANT_HEADER_MISMATCH"

    # 403 on cross-tenant query parameter
    viewer_a = _auth_headers(actor_id="vw-a", tenant_id="tenant-a", roles=["viewer"])
    cross_query = client.get(f"{BASE_PATH}?tenant_id=tenant-b", headers=viewer_a)
    assert cross_query.status_code == 403
    assert cross_query.json()["code"] == "TENANT_MISMATCH"

    # 403 on cross-tenant resource access (tenant-b reading tenant-a's session)
    viewer_b = _auth_headers(actor_id="vw-b", tenant_id="tenant-b", roles=["viewer"])
    cross_get = client.get(f"{BASE_PATH}/{session_id}", headers=viewer_b)
    assert cross_get.status_code == 403
    assert cross_get.json()["code"] == "R30_CROSS_TENANT_ACCESS"

    # 403 on viewer attempting write (POST and PATCH)
    viewer_post = client.post(
        BASE_PATH,
        json=_sample_spec(),
        headers={**viewer_a, "Idempotency-Key": "idem-viewer-write"},
    )
    assert viewer_post.status_code == 403
    assert viewer_post.json()["code"] == "FORBIDDEN_ROLE"

    viewer_patch = client.patch(
        f"{BASE_PATH}/{session_id}/edit",
        json={"expected_version": 1, "crdt_op": {"op_id": "denied"}},
        headers=viewer_a,
    )
    assert viewer_patch.status_code == 403
    assert viewer_patch.json()["code"] == "FORBIDDEN_ROLE"

    # 403 on editor attempting DELETE (admin required)
    editor_delete = client.delete(f"{BASE_PATH}/{session_id}", headers=editor_a)
    assert editor_delete.status_code == 403
    assert editor_delete.json()["code"] == "FORBIDDEN_ROLE"


def test_negative_cyclic_dag_conflicts_tamper_and_cascade_delete(
    f05_harness: tuple[TestClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, session_factory = f05_harness
    editor_headers = _auth_headers(
        actor_id="ed-a",
        tenant_id="tenant-a",
        roles=["editor"],
    )
    viewer_headers = _auth_headers(
        actor_id="vw-a",
        tenant_id="tenant-a",
        roles=["viewer"],
    )
    admin_headers = _auth_headers(
        actor_id="adm-a",
        tenant_id="tenant-a",
        roles=["admin"],
    )

    # 400 on cyclic policy DAG (A -> B -> A) during POST
    cyclic_spec = {
        "deck_id": "deck-cycle",
        "policy_dag": [
            {"rule_id": "rule_a", "depends_on": ["rule_b"], "action": "allow"},
            {"rule_id": "rule_b", "depends_on": ["rule_a"], "action": "deny"},
        ],
        "crdt_ops": [],
    }
    cycle_resp = client.post(
        BASE_PATH,
        json=cyclic_spec,
        headers={**editor_headers, "Idempotency-Key": "idem-cycle-1"},
    )
    assert cycle_resp.status_code == 400
    assert cycle_resp.json()["code"] == "R30_POLICY_CYCLE_DETECTED"

    # Create valid session
    create_resp = client.post(
        BASE_PATH,
        json=_sample_spec("deck-main"),
        headers={**editor_headers, "Idempotency-Key": "idem-main-1"},
    )
    assert create_resp.status_code == 201
    session_id = create_resp.json()["session_id"]

    # 409 on idempotency key conflict with different payload
    conflict_idem = client.post(
        BASE_PATH,
        json=_sample_spec("deck-different"),
        headers={**editor_headers, "Idempotency-Key": "idem-main-1"},
    )
    assert conflict_idem.status_code == 409
    assert conflict_idem.json()["code"] == "R30_IDEMPOTENCY_CONFLICT"

    # 400 on cyclic policy DAG during PATCH
    cycle_patch = client.patch(
        f"{BASE_PATH}/{session_id}/edit",
        json={
            "expected_version": 1,
            "crdt_op": {"op_id": "op-cycle"},
            "policy_dag": cyclic_spec["policy_dag"],
        },
        headers=editor_headers,
    )
    assert cycle_patch.status_code == 400
    assert cycle_patch.json()["code"] == "R30_POLICY_CYCLE_DETECTED"

    # Valid edit to advance version to 2
    edit_ok = client.patch(
        f"{BASE_PATH}/{session_id}/edit",
        json={"expected_version": 1, "crdt_op": {"op_id": "op-valid"}},
        headers=editor_headers,
    )
    assert edit_ok.status_code == 200
    assert edit_ok.json()["version"] == 2

    # 409 on stale expected_version
    stale_edit = client.patch(
        f"{BASE_PATH}/{session_id}/edit",
        json={"expected_version": 1, "crdt_op": {"op_id": "op-stale"}},
        headers=editor_headers,
    )
    assert stale_edit.status_code == 409
    assert stale_edit.json()["code"] == "R30_VERSION_CONFLICT"

    # Tamper detection on corrupted audit chain
    async def _corrupt_audit_entry() -> None:
        async with session_factory() as db:
            res = await db.execute(
                select(RjGammaCoreF05AuditEntry)
                .where(RjGammaCoreF05AuditEntry.session_id == session_id)
                .order_by(RjGammaCoreF05AuditEntry.step_index.asc())
            )
            first_entry = res.scalars().first()
            assert first_entry is not None
            first_entry.checksum = "f" * 64
            db.add(first_entry)
            await db.commit()

    asyncio.run(_corrupt_audit_entry())

    tamper_verify = client.get(f"{BASE_PATH}/{session_id}/verify", headers=viewer_headers)
    assert tamper_verify.status_code == 200
    tamper_body = tamper_verify.json()
    assert tamper_body["valid"] is False
    assert tamper_body["failure_reason"] is not None

    # Admin cascading DELETE + non-resurrection check
    del_resp = client.delete(f"{BASE_PATH}/{session_id}", headers=admin_headers)
    assert del_resp.status_code == 200
    del_body = del_resp.json()
    assert del_body["deleted"] is True
    assert del_body["audit_entries_purged"] == 2

    # Non-resurrection: GET returns 404 and DB has zero state/audit rows
    after_get = client.get(f"{BASE_PATH}/{session_id}", headers=viewer_headers)
    assert after_get.status_code == 404

    async def _count_remaining() -> tuple[int, int]:
        async with session_factory() as db:
            state_rows = (
                await db.execute(
                    select(RjGammaCoreF05State).where(RjGammaCoreF05State.id == session_id)
                )
            ).scalars().all()
            audit_rows = (
                await db.execute(
                    select(RjGammaCoreF05AuditEntry).where(
                        RjGammaCoreF05AuditEntry.session_id == session_id
                    )
                )
            ).scalars().all()
            return len(state_rows), len(audit_rows)

    remaining_states, remaining_audits = asyncio.run(_count_remaining())
    assert remaining_states == 0
    assert remaining_audits == 0
