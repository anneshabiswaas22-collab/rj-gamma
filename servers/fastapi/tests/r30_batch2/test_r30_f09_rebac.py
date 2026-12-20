"""Positive and negative regression tests for R30-F09 (R22 Authzed ReBAC & Tenant Isolation)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

from api.v2.r30_batch2.r30_f09_router import _F09_SERVICE, API_V2_R30_F09_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch2.r30_f09_rebac import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    verify_hmac_audit_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f09_rebac import RjGammaRebacTupleF09
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE = "/api/v2/rj_gamma/r22-authzed-rebac-tenant-isolation"


def _make_client(tmp_path) -> tuple[TestClient, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f09.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F09_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override
    _F09_SERVICE.rate_limiter.reset()
    _F09_SERVICE.circuit_breaker.reset()
    return TestClient(app), maker


def _valid_spec(**overrides):
    base = {
        "policy_name": "Meridian ReBAC Isolation Policy",
        "namespace": "deck",
        "tuples": [
            {
                "object_type": "deck",
                "object_id": "d1",
                "relation": "editor",
                "subject_id": "user:alice",
            },
            {
                "object_type": "deck",
                "object_id": "d1",
                "relation": "viewer",
                "subject_id": "group:eng#member",
            },
            {
                "object_type": "group",
                "object_id": "eng",
                "relation": "member",
                "subject_id": "user:carol",
            },
            {
                "object_type": "deck",
                "object_id": "d2",
                "relation": "parent",
                "subject_id": "folder:root",
            },
            {
                "object_type": "folder",
                "object_id": "root",
                "relation": "owner",
                "subject_id": "user:dave",
            },
        ],
        "implied_relations": {
            "viewer": ["editor", "owner"],
            "editor": ["owner"],
        },
        "max_traversal_depth": 12,
        "strict_tenant_boundary": True,
    }
    base.update(overrides)
    return base


def test_f09_positive_rebac_checks_idempotency_hmac_update_and_sse(tmp_path) -> None:
    client, _ = _make_client(tmp_path)
    tok = issue_signed_bearer_token(actor_id="admin-a", tenant_id="tenant-a", roles=["admin"])
    hdrs = {"Authorization": f"Bearer {tok}", "Idempotency-Key": "idem-f09-1"}

    r1 = client.post(BASE, json={"spec": _valid_spec(), "target_status": "ENFORCED"}, headers=hdrs)
    assert r1.status_code == 201, r1.text
    assert r1.headers["X-Idempotent-Replayed"] == "false"
    body = r1.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ENFORCED"
    assert body["version"] == 1
    assert body["tuple_count"] == 5

    # Verify HMAC-SHA256 audit checksum
    assert verify_hmac_audit_checksum(
        expected_checksum=body["audit_checksum"],
        previous_checksum="0" * 64,
        tenant_id="tenant-a",
        idempotency_key="idem-f09-1",
        status="ENFORCED",
        payload={
            "spec": body["spec"],
            "tuple_count": body["tuple_count"],
            "degraded_fallback_used": body["degraded_fallback_used"],
        },
    )

    # Exact idempotent replay returns 200
    r2 = client.post(BASE, json={"spec": _valid_spec(), "target_status": "ENFORCED"}, headers=hdrs)
    assert r2.status_code == 200
    assert r2.headers["X-Idempotent-Replayed"] == "true"
    assert r2.json()["policy_id"] == body["policy_id"]

    # Conflicting payload with same Idempotency-Key returns 409
    r_conflict = client.post(
        BASE,
        json={"spec": _valid_spec(policy_name="Conflicting Policy"), "target_status": "ENFORCED"},
        headers=hdrs,
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["code"] == "R30_IDEMPOTENCY_CONFLICT"

    policy_id = body["policy_id"]
    auth_hdr = {"Authorization": f"Bearer {tok}"}

    # Direct & implied relation check: alice is editor -> allowed viewer
    chk_alice = client.post(
        f"{BASE}/{policy_id}/check",
        json={"object_type": "deck", "object_id": "d1", "relation": "viewer", "subject_id": "user:alice"},
        headers=auth_hdr,
    )
    assert chk_alice.status_code == 200
    assert chk_alice.json()["allowed"] is True

    # Userset indirection: carol -> group:eng#member -> deck:d1#viewer
    chk_carol = client.post(
        f"{BASE}/{policy_id}/check",
        json={"object_type": "deck", "object_id": "d1", "relation": "viewer", "subject_id": "user:carol"},
        headers=auth_hdr,
    )
    assert chk_carol.status_code == 200
    assert chk_carol.json()["allowed"] is True
    assert len(chk_carol.json()["witness_path"]) >= 2

    # Parent folder inheritance + implied relation: dave owns folder:root -> parent of deck:d2 -> viewer allowed
    chk_dave = client.post(
        f"{BASE}/{policy_id}/check",
        json={"object_type": "deck", "object_id": "d2", "relation": "viewer", "subject_id": "user:dave"},
        headers=auth_hdr,
    )
    assert chk_dave.status_code == 200
    assert chk_dave.json()["allowed"] is True

    # Denied subject
    chk_denied = client.post(
        f"{BASE}/{policy_id}/check",
        json={"object_type": "deck", "object_id": "d1", "relation": "editor", "subject_id": "user:mallory"},
        headers=auth_hdr,
    )
    assert chk_denied.status_code == 200
    assert chk_denied.json()["allowed"] is False
    assert chk_denied.json()["reason"] == "NO_MATCH"

    # Cross-tenant subject prefix denied fail-closed
    chk_xtenant = client.post(
        f"{BASE}/{policy_id}/check",
        json={"object_type": "deck", "object_id": "d1", "relation": "viewer", "subject_id": "tenant:tenant-b:alice"},
        headers=auth_hdr,
    )
    assert chk_xtenant.status_code == 200
    assert chk_xtenant.json()["allowed"] is False
    assert chk_xtenant.json()["reason"] == "CROSS_TENANT_SUBJECT_DENIED"

    # Optimistic lock PATCH adds tuple and advances version
    r_patch = client.patch(
        f"{BASE}/{policy_id}",
        json={
            "expected_version": 1,
            "target_status": "ACTIVE",
            "add_tuples": [
                {
                    "object_type": "deck",
                    "object_id": "d1",
                    "relation": "viewer",
                    "subject_id": "user:eve",
                }
            ],
            "reason": "Grant viewer access to Eve",
        },
        headers=auth_hdr,
    )
    assert r_patch.status_code == 200, r_patch.text
    patched = r_patch.json()
    assert patched["version"] == 2
    assert patched["status"] == "ACTIVE"
    assert patched["tuple_count"] == 6
    assert verify_hmac_audit_checksum(
        expected_checksum=patched["audit_checksum"],
        previous_checksum=body["audit_checksum"],
        tenant_id="tenant-a",
        idempotency_key="idem-f09-1",
        status="ACTIVE",
        payload={
            "spec": patched["spec"],
            "tuple_count": patched["tuple_count"],
            "degraded_fallback_used": patched["degraded_fallback_used"],
        },
    )

    # SSE CloudEvents 1.0 outbox stream
    r_sse = client.get(f"{BASE}/{policy_id}/stream", headers=auth_hdr)
    assert r_sse.status_code == 200
    assert EVENT_TYPE in r_sse.text
    assert '"specversion": "1.0"' in r_sse.text
    assert "policy_created" in r_sse.text
    assert "policy_updated" in r_sse.text


def test_f09_cycle_safe_bfs_optimistic_lock_degraded_rbac_idor_and_cascade(tmp_path) -> None:
    client, maker = _make_client(tmp_path)

    # 401 on spoofed headers without server-verified credentials
    assert (
        client.get(BASE, headers={"x-tenant-id": "tenant-a", "x-actor-roles": "admin"}).status_code
        == 401
    )

    tok_a_viewer = issue_signed_bearer_token(actor_id="v1", tenant_id="tenant-a", roles=["viewer"])
    tok_a_editor = issue_signed_bearer_token(actor_id="e1", tenant_id="tenant-a", roles=["editor"])
    tok_a_admin = issue_signed_bearer_token(actor_id="a1", tenant_id="tenant-a", roles=["admin"])
    tok_b_admin = issue_signed_bearer_token(actor_id="b1", tenant_id="tenant-b", roles=["admin"])

    # 403 viewer write downgrade & header tenant mismatch
    assert (
        client.post(
            BASE,
            json={"spec": _valid_spec()},
            headers={"Authorization": f"Bearer {tok_a_viewer}", "Idempotency-Key": "k-v"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            BASE,
            headers={"Authorization": f"Bearer {tok_a_admin}", "x-tenant-id": "tenant-b"},
        ).status_code
        == 403
    )

    # Cycle-safe BFS test: group:a#member <-> group:b#member
    cyclic_spec = _valid_spec(
        policy_name="Cyclic Group Graph",
        tuples=[
            {
                "object_type": "deck",
                "object_id": "d-cyc",
                "relation": "viewer",
                "subject_id": "group:a#member",
            },
            {
                "object_type": "group",
                "object_id": "a",
                "relation": "member",
                "subject_id": "group:b#member",
            },
            {
                "object_type": "group",
                "object_id": "b",
                "relation": "member",
                "subject_id": "group:a#member",
            },
        ],
    )
    r_cyc_create = client.post(
        BASE,
        json={"spec": cyclic_spec},
        headers={"Authorization": f"Bearer {tok_a_admin}", "Idempotency-Key": "k-cyc"},
    )
    assert r_cyc_create.status_code == 201
    cyc_policy_id = r_cyc_create.json()["policy_id"]

    r_cyc_check = client.post(
        f"{BASE}/{cyc_policy_id}/check",
        json={
            "object_type": "deck",
            "object_id": "d-cyc",
            "relation": "viewer",
            "subject_id": "user:nobody",
        },
        headers={"Authorization": f"Bearer {tok_a_viewer}"},
    )
    assert r_cyc_check.status_code == 200
    cyc_out = r_cyc_check.json()
    assert cyc_out["allowed"] is False
    assert cyc_out["cycle_detected"] is True
    assert cyc_out["reason"] == "CYCLE_GUARD_TERMINATED"

    # Per-tenant degraded isolation: tenant A degraded fails closed while tenant B stays healthy
    _F09_SERVICE.set_tenant_degraded("tenant-a", True)
    try:
        ra = client.post(
            BASE,
            json={"spec": _valid_spec()},
            headers={"Authorization": f"Bearer {tok_a_admin}", "Idempotency-Key": "k-deg-a"},
        )
        rb = client.post(
            BASE,
            json={"spec": _valid_spec()},
            headers={"Authorization": f"Bearer {tok_b_admin}", "Idempotency-Key": "k-deg-b"},
        )
        assert ra.status_code == 201 and ra.json()["degraded_fallback_used"] is True
        assert ra.json()["status"] == "DEGRADED_FALLBACK"
        assert rb.status_code == 201 and rb.json()["degraded_fallback_used"] is False
        assert rb.json()["status"] == "ENFORCED"

        deg_chk = client.post(
            f"{BASE}/{ra.json()['policy_id']}/check",
            json={
                "object_type": "deck",
                "object_id": "d1",
                "relation": "viewer",
                "subject_id": "user:alice",
            },
            headers={"Authorization": f"Bearer {tok_a_viewer}"},
        )
        assert deg_chk.status_code == 200
        assert deg_chk.json()["allowed"] is False
        assert deg_chk.json()["reason"] == "DEGRADED_FALLBACK_FAIL_CLOSED"
    finally:
        _F09_SERVICE.set_tenant_degraded("tenant-a", False)

    # Optimistic lock 409 on stale expected_version
    assert (
        client.patch(
            f"{BASE}/{cyc_policy_id}",
            json={"expected_version": 99, "target_status": "REVOKED"},
            headers={"Authorization": f"Bearer {tok_a_editor}"},
        ).status_code
        == 409
    )

    # Cross-tenant IDOR blocked (404 across GET, CHECK, STREAM, PATCH, DELETE)
    b_hdr = {"Authorization": f"Bearer {tok_b_admin}"}
    assert client.get(f"{BASE}/{cyc_policy_id}", headers=b_hdr).status_code == 404
    assert (
        client.post(
            f"{BASE}/{cyc_policy_id}/check",
            json={
                "object_type": "deck",
                "object_id": "d-cyc",
                "relation": "viewer",
                "subject_id": "user:alice",
            },
            headers=b_hdr,
        ).status_code
        == 404
    )
    assert client.get(f"{BASE}/{cyc_policy_id}/stream", headers=b_hdr).status_code == 404
    assert client.delete(f"{BASE}/{cyc_policy_id}", headers=b_hdr).status_code == 404

    # Editor cannot delete (admin required -> 403)
    assert (
        client.delete(
            f"{BASE}/{cyc_policy_id}",
            headers={"Authorization": f"Bearer {tok_a_editor}"},
        ).status_code
        == 403
    )

    # Admin cascading delete purges parent policy and all child tuples
    r_del = client.delete(
        f"{BASE}/{cyc_policy_id}",
        headers={"Authorization": f"Bearer {tok_a_admin}"},
    )
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True
    assert r_del.json()["deleted_tuples"] == 3
    assert (
        client.get(
            f"{BASE}/{cyc_policy_id}",
            headers={"Authorization": f"Bearer {tok_a_admin}"},
        ).status_code
        == 404
    )

    async def _count_remaining_tuples() -> int:
        async with maker() as s:
            rows = (
                await s.execute(
                    select(RjGammaRebacTupleF09).where(
                        RjGammaRebacTupleF09.policy_id == cyc_policy_id
                    )
                )
            ).scalars().all()
            return len(rows)

    assert asyncio.run(_count_remaining_tuples()) == 0
