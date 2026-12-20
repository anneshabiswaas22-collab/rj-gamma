"""Positive and negative regression tests for R30-F02 (Prompt/Doc-to-Editable PPTX Engine)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

from api.v2.r30_batch1.r30_f02_router import _F02_SERVICE, API_V2_R30_F02_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE = "/api/v2/rj_gamma/prompt-doc-to-editable-pptx-engine"


def _make_client(tmp_path) -> TestClient:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f02.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F02_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override
    return TestClient(app)


def _valid_spec(**overrides):
    base = {
        "title": "Q4 Board Deck",
        "source_markdown": "# Executive Summary\n- Revenue grew 34%\n# Roadmap\n- Shipped 5 enterprise engines",
        "max_slides": 5,
        "editable_xml_mode": True,
    }
    base.update(overrides)
    return base


def test_f02_positive_compile_cache_determinism_patch_sse_and_usage(tmp_path) -> None:
    client = _make_client(tmp_path)
    tok = issue_signed_bearer_token(actor_id="u1", tenant_id="tenant-f02", roles=["admin"])

    r1 = client.post(
        BASE,
        json={"spec": _valid_spec()},
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "idem-f02-1"},
    )
    assert r1.status_code == 201, r1.text
    b1 = r1.json()
    assert b1["blueprint"]["slide_count"] == 2
    assert b1["cache_hit"] is False

    # Same content under new idempotency key hits deterministic content cache
    r_cache = client.post(
        BASE,
        json={"spec": _valid_spec()},
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "idem-f02-2"},
    )
    assert r_cache.status_code == 201
    assert r_cache.json()["cache_hit"] is True
    assert r_cache.json()["blueprint"] == b1["blueprint"]

    # Optimistic patch
    r_patch = client.patch(
        f"{BASE}/{b1['resource_id']}",
        json={
            "expected_version": 1,
            "title": "Q4 Board Deck v2",
            "source_markdown": "# Updated Executive Summary\n- ARR crossed milestone",
        },
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["version"] == 2

    # SSE stream
    r_sse = client.get(f"{BASE}/{b1['resource_id']}/stream", headers={"Authorization": f"Bearer {tok}"})
    assert r_sse.status_code == 200
    assert "com.atelier.r30.prompt_doc_to_editable_pptx_engine.v1" in r_sse.text


def test_f02_negative_auth_conflict_degraded_isolation_and_immutable_usage_on_delete(tmp_path) -> None:
    client = _make_client(tmp_path)
    assert client.get(f"{BASE}/usage", headers={"x-tenant-id": "tenant-a", "x-actor-roles": "admin"}).status_code == 401

    tok_viewer = issue_signed_bearer_token(actor_id="v1", tenant_id="tenant-a", roles=["viewer"])
    tok_a = issue_signed_bearer_token(actor_id="a1", tenant_id="tenant-a", roles=["admin"])
    tok_b = issue_signed_bearer_token(actor_id="b1", tenant_id="tenant-b", roles=["admin"])

    assert client.post(
        BASE,
        json={"spec": _valid_spec()},
        headers={"Authorization": f"Bearer {tok_viewer}", "Idempotency-Key": "k-v"},
    ).status_code == 403

    _F02_SERVICE.set_tenant_degraded("tenant-a", True)
    try:
        ra = client.post(
            BASE,
            json={"spec": _valid_spec()},
            headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": "k-a1"},
        )
        rb = client.post(
            BASE,
            json={"spec": _valid_spec()},
            headers={"Authorization": f"Bearer {tok_b}", "Idempotency-Key": "k-b1"},
        )
        assert ra.status_code == 201 and ra.json()["degraded_fallback_used"] is True
        assert rb.status_code == 201 and rb.json()["degraded_fallback_used"] is False
    finally:
        _F02_SERVICE.set_tenant_degraded("tenant-a", False)

    job_id = ra.json()["resource_id"]
    # 409 idempotency payload conflict
    assert client.post(
        BASE,
        json={"spec": _valid_spec(title="Different Title")},
        headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": "k-a1"},
    ).status_code == 409

    # 409 stale expected_version
    assert client.patch(
        f"{BASE}/{job_id}",
        json={"expected_version": 5, "title": "Stale", "source_markdown": "# Stale update content"},
        headers={"Authorization": f"Bearer {tok_a}"},
    ).status_code == 409

    # Immutable usage accounting: DELETE must NOT decrement consumed tokens
    usage_before = client.get(f"{BASE}/usage", headers={"Authorization": f"Bearer {tok_a}"}).json()
    assert usage_before["total_tokens_consumed"] > 0

    assert client.delete(f"{BASE}/{job_id}", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 200
    assert client.get(f"{BASE}/{job_id}", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 404

    usage_after = client.get(f"{BASE}/usage", headers={"Authorization": f"Bearer {tok_a}"}).json()
    assert usage_after["total_tokens_consumed"] == usage_before["total_tokens_consumed"]
