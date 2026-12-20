"""Positive and negative regression tests for R30-F08 (Enterprise Template Governance R22)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

from api.v2.r30_batch2.r30_f08_router import _F08_SERVICE, API_V2_R30_F08_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch2.r30_f08_template_gov import (
    EVENT_TYPE,
    GENESIS_CHECKSUM,
    SCHEMA_VERSION,
    verify_hmac_audit_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f08_template_gov import RjGammaCoreF08Policy, RjGammaCoreF08State
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE = "/api/v2/rj_gamma/enterprise-template-governance-r22"


def _make_client(tmp_path) -> tuple[TestClient, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f08.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F08_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override
    return TestClient(app), maker


def _valid_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "template_name": "Meridian Board Governance Template",
        "template_key": "tpl-meridian-board",
        "abi_version": "1.0",
        "target_status": "ACTIVE",
        "policies": [
            {
                "capability_scope": "template.read",
                "max_cpu_ms": 500,
                "max_memory_mb": 256,
            },
            {
                "capability_scope": "template.render",
                "max_cpu_ms": 1200,
                "max_memory_mb": 512,
            },
        ],
        "lifecycle_hooks": [
            {
                "hook_id": "h3-seal",
                "phase": "seal",
                "depends_on": ["h2-render"],
                "required_capabilities": ["template.read"],
                "estimated_cpu_ms": 100,
                "estimated_memory_mb": 64,
            },
            {
                "hook_id": "h1-init",
                "phase": "init",
                "depends_on": [],
                "required_capabilities": ["template.read"],
                "estimated_cpu_ms": 120,
                "estimated_memory_mb": 64,
            },
            {
                "hook_id": "h2-render",
                "phase": "render",
                "depends_on": ["h1-init"],
                "required_capabilities": ["template.render"],
                "estimated_cpu_ms": 400,
                "estimated_memory_mb": 256,
            },
        ],
        "metadata": {"department": "finance"},
    }
    base.update(overrides)
    return base


def _reconstruct_seal_payload(body: dict[str, Any], *, prior_history: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "template_name": body["template_name"],
        "template_key": body["template_key"],
        "metadata": body["metadata"],
        "lifecycle_hooks": body["lifecycle_hooks"],
        "schedule": body["schedule"],
        "quota_summary": body["quota_summary"],
        "degraded_fallback_used": body["degraded_fallback_used"],
        "isolate_mode": body["isolate_mode"],
        "previous_checksum": body["previous_checksum"],
        "history": prior_history,
    }


def test_f08_positive_kahn_order_abi_lens_hmac_idempotency_optimistic_lock_and_sse(tmp_path) -> None:
    _F08_SERVICE.reset_tenant_resilience()
    client, _maker = _make_client(tmp_path)
    tok = issue_signed_bearer_token(actor_id="u-admin", tenant_id="tenant-alpha", roles=["admin"])
    hdrs = {"Authorization": f"Bearer {tok}", "Idempotency-Key": "idem-f08-001"}

    r1 = client.post(BASE, json=_valid_payload(), headers=hdrs)
    assert r1.status_code == 201, r1.text
    assert r1.headers["X-Idempotent-Replayed"] == "false"
    body = r1.json()

    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["version"] == 1
    assert body["abi_version"] == "1.0"
    assert body["schedule"]["execution_order"] == ["h1-init", "h2-render", "h3-seal"]
    assert body["schedule"]["abi_lens"]["lens_id"] == "abi_lens_v1_0_to_v2_0"
    assert body["schedule"]["abi_lens"]["target_abi"] == "2.0"
    assert len(body["policies"]) == 2

    # Verify HMAC-SHA256 seal integrity and tamper detection
    seal_doc = _reconstruct_seal_payload(body, prior_history=[])
    assert verify_hmac_audit_checksum(
        expected_checksum=body["audit_checksum"],
        previous_checksum=GENESIS_CHECKSUM,
        tenant_id="tenant-alpha",
        idempotency_key="idem-f08-001",
        status="ACTIVE",
        abi_version="1.0",
        payload=seal_doc,
    )
    assert not verify_hmac_audit_checksum(
        expected_checksum="f" * 64,
        previous_checksum=GENESIS_CHECKSUM,
        tenant_id="tenant-alpha",
        idempotency_key="idem-f08-001",
        status="ACTIVE",
        abi_version="1.0",
        payload=seal_doc,
    )

    # Exact idempotent replay returns 200 and same template_id
    r2 = client.post(BASE, json=_valid_payload(), headers=hdrs)
    assert r2.status_code == 200
    assert r2.headers["X-Idempotent-Replayed"] == "true"
    assert r2.json()["template_id"] == body["template_id"]

    # Conflicting payload with same Idempotency-Key returns 409
    r_conflict = client.post(
        BASE,
        json=_valid_payload(template_name="Mutated Name"),
        headers=hdrs,
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["code"] == "R30_IDEMPOTENCY_CONFLICT"

    # List & Get endpoints
    r_list = client.get(BASE, headers={"Authorization": f"Bearer {tok}"})
    assert r_list.status_code == 200
    assert r_list.json()["count"] == 1

    r_get = client.get(f"{BASE}/{body['template_id']}", headers={"Authorization": f"Bearer {tok}"})
    assert r_get.status_code == 200
    assert r_get.json()["template_id"] == body["template_id"]

    # Optimistic locking PATCH update (ABI upgrade 1.0 -> 2.0 + status SUSPENDED)
    r_patch = client.patch(
        f"{BASE}/{body['template_id']}",
        json={
            "expected_version": 1,
            "target_status": "SUSPENDED",
            "abi_version": "2.0",
            "reason": "Scheduled ABI v2.0 migration",
        },
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_patch.status_code == 200, r_patch.text
    patched = r_patch.json()
    assert patched["version"] == 2
    assert patched["status"] == "SUSPENDED"
    assert patched["abi_version"] == "2.0"
    assert patched["schedule"]["abi_lens"]["lens_id"] == "abi_lens_v2_0_identity"

    # Stale expected_version returns 409
    r_stale = client.patch(
        f"{BASE}/{body['template_id']}",
        json={"expected_version": 1, "target_status": "ACTIVE"},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["code"] == "R30_VERSION_CONFLICT"

    # SSE stream emits CloudEvents 1.0 envelopes for both versions
    r_sse = client.get(
        f"{BASE}/{body['template_id']}/stream",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_sse.status_code == 200
    assert "text/event-stream" in r_sse.headers["content-type"]
    assert f"event: {EVENT_TYPE}" in r_sse.text
    data_lines = [ln[6:] for ln in r_sse.text.splitlines() if ln.startswith("data: ")]
    assert len(data_lines) == 2
    first_evt = json.loads(data_lines[0])
    assert first_evt["specversion"] == "1.0"
    assert first_evt["type"] == EVENT_TYPE
    assert first_evt["tenantid"] == "tenant-alpha"


def test_f08_negative_dag_cycle_quotas_capabilities_and_abi(tmp_path) -> None:
    _F08_SERVICE.reset_tenant_resilience()
    client, _maker = _make_client(tmp_path)
    tok = issue_signed_bearer_token(actor_id="u-ed", tenant_id="tenant-beta", roles=["editor"])

    # Missing Idempotency-Key -> 400
    r_missing = client.post(
        BASE,
        json=_valid_payload(),
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_missing.status_code == 400
    assert r_missing.json()["code"] == "R30_MISSING_IDEMPOTENCY_KEY"

    # Kahn DAG cycle rejection -> 400
    cyclic_hooks = [
        {
            "hook_id": "a",
            "phase": "init",
            "depends_on": ["b"],
            "required_capabilities": ["template.read"],
            "estimated_cpu_ms": 50,
            "estimated_memory_mb": 32,
        },
        {
            "hook_id": "b",
            "phase": "render",
            "depends_on": ["a"],
            "required_capabilities": ["template.render"],
            "estimated_cpu_ms": 50,
            "estimated_memory_mb": 32,
        },
    ]
    r_cycle = client.post(
        BASE,
        json=_valid_payload(lifecycle_hooks=cyclic_hooks),
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "k-cycle"},
    )
    assert r_cycle.status_code == 400
    assert r_cycle.json()["code"] == "R30_DAG_CYCLE_DETECTED"

    # Hard CPU quota exceeded -> 422
    r_cpu = client.post(
        BASE,
        json=_valid_payload(
            policies=[{"capability_scope": "template.read", "max_cpu_ms": 9999, "max_memory_mb": 256}]
        ),
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "k-cpu"},
    )
    assert r_cpu.status_code == 422
    assert r_cpu.json()["code"] == "R30_QUOTA_EXCEEDED"

    # Hard RAM quota exceeded -> 422
    r_ram = client.post(
        BASE,
        json=_valid_payload(
            policies=[{"capability_scope": "template.read", "max_cpu_ms": 500, "max_memory_mb": 4096}]
        ),
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "k-ram"},
    )
    assert r_ram.status_code == 422
    assert r_ram.json()["code"] == "R30_QUOTA_EXCEEDED"

    # Forbidden capability scope -> 422
    r_cap = client.post(
        BASE,
        json=_valid_payload(
            policies=[{"capability_scope": "exec.shell", "max_cpu_ms": 200, "max_memory_mb": 64}]
        ),
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "k-cap"},
    )
    assert r_cap.status_code == 422
    assert r_cap.json()["code"] == "R30_FORBIDDEN_CAPABILITY"

    # Unsupported ABI version -> 422
    r_abi = client.post(
        BASE,
        json=_valid_payload(abi_version="9.9"),
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "k-abi"},
    )
    assert r_abi.status_code == 422
    assert r_abi.json()["code"] == "R30_UNSUPPORTED_ABI_VERSION"


def test_f08_degraded_isolation_rbac_idor_and_cascading_delete(tmp_path) -> None:
    _F08_SERVICE.reset_tenant_resilience()
    client, maker = _make_client(tmp_path)

    # 401 on spoofed raw headers without valid token
    assert client.get(
        BASE,
        headers={"x-tenant-id": "tenant-a", "x-actor-roles": "admin"},
    ).status_code == 401

    tok_a_viewer = issue_signed_bearer_token(actor_id="v-a", tenant_id="tenant-a", roles=["viewer"])
    tok_a_editor = issue_signed_bearer_token(actor_id="e-a", tenant_id="tenant-a", roles=["editor"])
    tok_a_admin = issue_signed_bearer_token(actor_id="a-a", tenant_id="tenant-a", roles=["admin"])
    tok_b_admin = issue_signed_bearer_token(actor_id="a-b", tenant_id="tenant-b", roles=["admin"])

    # 403 viewer cannot create; tenant header mismatch blocked
    assert client.post(
        BASE,
        json=_valid_payload(),
        headers={"Authorization": f"Bearer {tok_a_viewer}", "Idempotency-Key": "k-v"},
    ).status_code == 403
    assert client.get(
        BASE,
        headers={"Authorization": f"Bearer {tok_a_admin}", "x-tenant-id": "tenant-b"},
    ).status_code == 403

    # Per-tenant degraded isolation via circuit breaker: 5 failures open tenant-a ONLY
    try:
        for _ in range(5):
            _F08_SERVICE.record_isolate_failure("tenant-a")

        ra = client.post(
            BASE,
            json=_valid_payload(),
            headers={"Authorization": f"Bearer {tok_a_editor}", "Idempotency-Key": "k-deg-a"},
        )
        rb = client.post(
            BASE,
            json=_valid_payload(),
            headers={"Authorization": f"Bearer {tok_b_admin}", "Idempotency-Key": "k-deg-b"},
        )
        assert ra.status_code == 201 and ra.json()["degraded_fallback_used"] is True
        assert ra.json()["status"] == "DEGRADED_FALLBACK"
        assert rb.status_code == 201 and rb.json()["degraded_fallback_used"] is False
        assert rb.json()["status"] == "ACTIVE"
    finally:
        _F08_SERVICE.reset_tenant_resilience()

    tpl_a_id = ra.json()["template_id"]

    # Cross-tenant IDOR blocked (404 on GET, PATCH, stream, DELETE)
    assert client.get(
        f"{BASE}/{tpl_a_id}",
        headers={"Authorization": f"Bearer {tok_b_admin}"},
    ).status_code == 404
    assert client.patch(
        f"{BASE}/{tpl_a_id}",
        json={"expected_version": 1, "target_status": "RETIRED"},
        headers={"Authorization": f"Bearer {tok_b_admin}"},
    ).status_code == 404
    assert client.get(
        f"{BASE}/{tpl_a_id}/stream",
        headers={"Authorization": f"Bearer {tok_b_admin}"},
    ).status_code == 404
    assert client.delete(
        f"{BASE}/{tpl_a_id}",
        headers={"Authorization": f"Bearer {tok_b_admin}"},
    ).status_code == 404

    # Editor cannot delete (admin required -> 403)
    assert client.delete(
        f"{BASE}/{tpl_a_id}",
        headers={"Authorization": f"Bearer {tok_a_editor}"},
    ).status_code == 403

    # Admin cascading delete removes state row AND child policy rows
    r_del = client.delete(
        f"{BASE}/{tpl_a_id}",
        headers={"Authorization": f"Bearer {tok_a_admin}"},
    )
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True
    assert r_del.json()["deleted_policies"] == 2

    assert client.get(
        f"{BASE}/{tpl_a_id}",
        headers={"Authorization": f"Bearer {tok_a_admin}"},
    ).status_code == 404

    async def _count_orphans() -> tuple[int, int]:
        async with maker() as session:
            states = (
                await session.execute(
                    select(RjGammaCoreF08State).where(RjGammaCoreF08State.id == tpl_a_id)
                )
            ).scalars().all()
            policies = (
                await session.execute(
                    select(RjGammaCoreF08Policy).where(
                        RjGammaCoreF08Policy.template_id == tpl_a_id
                    )
                )
            ).scalars().all()
            return len(states), len(policies)

    assert asyncio.run(_count_orphans()) == (0, 0)
