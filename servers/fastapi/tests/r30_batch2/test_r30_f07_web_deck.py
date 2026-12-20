"""Positive and negative regression tests for R30-F07 (Interactive Web Deck & Viewer Analytics)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

import pytest
from api.v2.r30_batch2.r30_f07_router import _F07_SERVICE, API_V2_R30_F07_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch2.r30_f07_web_deck import (
    EVENT_TYPE,
    GENESIS_CHECKSUM,
    compute_exponential_jitter_backoff_seconds,
    verify_hmac_audit_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f07_web_deck import RjGammaCoreF07Delivery, RjGammaCoreF07State
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE = "/api/v2/rj_gamma/interactive-web-deck-viewer-analytics"


def _make_client(tmp_path) -> tuple[TestClient, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f07.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F07_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override
    _F07_SERVICE.reset_circuit_breaker()
    return TestClient(app), maker


def _valid_deck_payload(**overrides):
    base = {
        "title": "Q4 Interactive Product Deck",
        "slug": "q4-interactive-deck",
        "presentation_id": "pres-f07-001",
        "webhook_url": "https://webhooks.example.com/r30/f07",
        "target_status": "PUBLISHED",
        "slides": [
            {
                "slide_index": 0,
                "slide_title": "Executive Overview",
                "views": 12,
                "unique_viewers": 10,
                "avg_dwell_ms": 5400,
                "cta_clicks": 2,
            },
            {
                "slide_index": 1,
                "slide_title": "Pricing & Rollout",
                "views": 9,
                "unique_viewers": 8,
                "avg_dwell_ms": 6200,
                "cta_clicks": 4,
            },
        ],
    }
    base.update(overrides)
    return base


def test_f07_positive_lifecycle_idempotency_patch_sse_and_hmac(tmp_path) -> None:
    client, _maker = _make_client(tmp_path)
    tok = issue_signed_bearer_token(actor_id="u-admin", tenant_id="tenant-a", roles=["admin"])
    hdrs = {"Authorization": f"Bearer {tok}", "Idempotency-Key": "idem-f07-create-1"}

    # Create deck -> 201
    r1 = client.post(BASE, json=_valid_deck_payload(), headers=hdrs)
    assert r1.status_code == 201, r1.text
    assert r1.headers.get("X-Idempotent-Replayed") == "false"
    body = r1.json()
    deck_id = body["deck_id"]
    assert body["status"] == "PUBLISHED"
    assert body["version"] == 1
    assert body["analytics"]["total_views"] == 21
    assert verify_hmac_audit_checksum(
        expected_checksum=body["audit_checksum"],
        previous_checksum=GENESIS_CHECKSUM,
        tenant_id="tenant-a",
        idempotency_key="idem-f07-create-1",
        status="PUBLISHED",
        payload={
            "title": body["title"],
            "slug": body["slug"],
            "presentation_id": body["presentation_id"],
            "webhook_url": body["webhook_url"],
            "require_passcode": body["require_passcode"],
            "allow_downloads": body["allow_downloads"],
            "degraded_fallback_used": body["degraded_fallback_used"],
            "slides": body["slides"],
            "analytics": body["analytics"],
        },
    )

    # Exact replay -> 200
    r2 = client.post(BASE, json=_valid_deck_payload(), headers=hdrs)
    assert r2.status_code == 200
    assert r2.headers.get("X-Idempotent-Replayed") == "true"
    assert r2.json()["deck_id"] == deck_id

    # Conflicting payload with same Idempotency-Key -> 409
    r_conflict = client.post(
        BASE,
        json=_valid_deck_payload(title="Conflicting Title"),
        headers=hdrs,
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["code"] == "R30_IDEMPOTENCY_CONFLICT"

    # List & Get
    r_list = client.get(BASE, headers={"Authorization": f"Bearer {tok}"})
    assert r_list.status_code == 200
    assert r_list.json()["count"] == 1

    r_get = client.get(f"{BASE}/{deck_id}", headers={"Authorization": f"Bearer {tok}"})
    assert r_get.status_code == 200
    assert r_get.json()["deck_id"] == deck_id

    # Optimistic-locked PATCH
    r_patch = client.patch(
        f"{BASE}/{deck_id}",
        json={"expected_version": 1, "title": "Updated Q4 Deck", "require_passcode": True},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["version"] == 2
    assert r_patch.json()["title"] == "Updated Q4 Deck"

    # Stale version -> 409
    r_stale = client.patch(
        f"{BASE}/{deck_id}",
        json={"expected_version": 1, "title": "Stale Write"},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_stale.status_code == 409

    # SSE stream emits CloudEvents 1.0 payload
    r_sse = client.get(f"{BASE}/{deck_id}/stream", headers={"Authorization": f"Bearer {tok}"})
    assert r_sse.status_code == 200
    assert "text/event-stream" in r_sse.headers["content-type"]
    assert EVENT_TYPE in r_sse.text
    assert '"specversion":"1.0"' in r_sse.text


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://[::1]/hook",
        "https://10.0.0.12/hook",
        "https://192.168.1.42/hook",
        "https://169.254.169.254/latest/meta-data/",
        "https://metadata.google.internal/computeMetadata/v1/",
        "http://webhooks.example.com/non-https",
        "ftp://webhooks.example.com/invalid-scheme",
        "https://user:pass@webhooks.example.com/userinfo",
    ],
)
def test_f07_ssrf_validation_rejects_unsafe_and_non_https_urls_422(tmp_path, bad_url: str) -> None:
    client, _maker = _make_client(tmp_path)
    tok = issue_signed_bearer_token(actor_id="u1", tenant_id="tenant-ssrf", roles=["editor"])

    # Rejected on deck creation
    r_create = client.post(
        BASE,
        json=_valid_deck_payload(webhook_url=bad_url),
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": f"idem-ssrf-{hash(bad_url)}"},
    )
    assert r_create.status_code == 422, r_create.text
    assert r_create.json()["code"] == "R30_SSRF_BLOCKED"

    # Create a valid deck and verify SSRF is also rejected on /dispatch
    r_ok = client.post(
        BASE,
        json=_valid_deck_payload(),
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "idem-valid-deck"},
    )
    assert r_ok.status_code == 201
    deck_id = r_ok.json()["deck_id"]

    r_disp = client.post(
        f"{BASE}/{deck_id}/dispatch",
        json={
            "target_url": bad_url,
            "viewer_session_id": "sess-1",
            "slide_index": 0,
            "dwell_ms": 1500,
        },
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "dlv-ssrf-1"},
    )
    assert r_disp.status_code == 422, r_disp.text
    assert r_disp.json()["code"] == "R30_SSRF_BLOCKED"


def test_f07_idempotent_dispatch_zero_duplicate_side_effects(tmp_path) -> None:
    client, maker = _make_client(tmp_path)
    tok = issue_signed_bearer_token(actor_id="e1", tenant_id="tenant-idem", roles=["editor"])

    r_create = client.post(
        BASE,
        json=_valid_deck_payload(),
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "deck-idem-1"},
    )
    assert r_create.status_code == 201
    deck_id = r_create.json()["deck_id"]

    dispatch_payload = {
        "viewer_session_id": "viewer-abc",
        "slide_index": 0,
        "dwell_ms": 3200,
        "interaction_type": "slide_view",
    }
    disp_hdrs = {"Authorization": f"Bearer {tok}", "Idempotency-Key": "dlv-key-unique-1"}

    d1 = client.post(f"{BASE}/{deck_id}/dispatch", json=dispatch_payload, headers=disp_hdrs)
    assert d1.status_code == 201, d1.text
    b1 = d1.json()
    assert b1["status"] == "DELIVERED"
    assert b1["replayed"] is False
    assert b1["side_effects_executed"] == 1
    assert b1["cloudevent"]["specversion"] == "1.0"
    assert b1["cloudevent"]["type"] == EVENT_TYPE

    # Retry with the same delivery_key -> 0 duplicate side effects & 0 duplicate rows
    d2 = client.post(f"{BASE}/{deck_id}/dispatch", json=dispatch_payload, headers=disp_hdrs)
    assert d2.status_code == 200, d2.text
    b2 = d2.json()
    assert b2["delivery_id"] == b1["delivery_id"]
    assert b2["replayed"] is True
    assert b2["side_effects_executed"] == 1
    assert d2.headers.get("X-Idempotent-Replayed") == "true"

    # Conflicting payload with same delivery_key -> 409
    d_conflict = client.post(
        f"{BASE}/{deck_id}/dispatch",
        json={**dispatch_payload, "dwell_ms": 9999},
        headers=disp_hdrs,
    )
    assert d_conflict.status_code == 409

    async def _count_deliveries() -> int:
        async with maker() as session:
            rows = (
                await session.execute(
                    select(RjGammaCoreF07Delivery).where(RjGammaCoreF07Delivery.deck_id == deck_id)
                )
            ).scalars().all()
            return len(rows)

    assert asyncio.run(_count_deliveries()) == 1


def test_f07_exponential_backoff_and_per_target_circuit_breaker(tmp_path) -> None:
    client, _maker = _make_client(tmp_path)
    tok_a = issue_signed_bearer_token(actor_id="a1", tenant_id="tenant-cb-a", roles=["editor"])
    tok_b = issue_signed_bearer_token(actor_id="b1", tenant_id="tenant-cb-b", roles=["editor"])

    # Verify bounded exponential jitter backoff helper
    b1 = compute_exponential_jitter_backoff_seconds(1, base_seconds=1.0, max_seconds=60.0)
    b4 = compute_exponential_jitter_backoff_seconds(4, base_seconds=1.0, max_seconds=60.0)
    assert 1.0 <= b1 <= 1.25
    assert 8.0 <= b4 <= 10.0

    deck_a = client.post(
        BASE,
        json=_valid_deck_payload(webhook_url="https://flaky.example.com/hook"),
        headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": "cb-deck-a"},
    ).json()["deck_id"]
    deck_b = client.post(
        BASE,
        json=_valid_deck_payload(webhook_url="https://flaky.example.com/hook"),
        headers={"Authorization": f"Bearer {tok_b}", "Idempotency-Key": "cb-deck-b"},
    ).json()["deck_id"]

    # 4 transient failures schedule exponential backoff retries (202)
    for i in range(4):
        r_fail = client.post(
            f"{BASE}/{deck_a}/dispatch",
            json={
                "viewer_session_id": f"vs-{i}",
                "slide_index": 0,
                "dwell_ms": 1000,
                "simulate_failure": True,
            },
            headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": f"cb-fail-{i}"},
        )
        assert r_fail.status_code == 202, r_fail.text
        data = r_fail.json()
        assert data["status"] == "RETRY_SCHEDULED"
        assert data["next_retry_at"] is not None
        assert data["retry_delay_seconds"] >= 1.0

    # 5th failure trips per-target circuit breaker -> 503 CIRCUIT_OPEN
    r_trip = client.post(
        f"{BASE}/{deck_a}/dispatch",
        json={
            "viewer_session_id": "vs-trip",
            "slide_index": 0,
            "dwell_ms": 1000,
            "simulate_failure": True,
        },
        headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": "cb-fail-trip"},
    )
    assert r_trip.status_code == 503
    assert r_trip.json()["status"] == "CIRCUIT_OPEN"
    assert r_trip.json()["circuit_open"] is True

    # Subsequent call to same target fails fast with 503 even without simulate_failure
    r_open = client.post(
        f"{BASE}/{deck_a}/dispatch",
        json={"viewer_session_id": "vs-after", "slide_index": 0, "dwell_ms": 1000},
        headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": "cb-open-check"},
    )
    assert r_open.status_code == 503
    assert r_open.json()["status"] == "CIRCUIT_OPEN"

    # Per-target isolation: healthy target for SAME tenant still succeeds (201)
    r_other_target = client.post(
        f"{BASE}/{deck_a}/dispatch",
        json={
            "target_url": "https://healthy.example.com/hook",
            "viewer_session_id": "vs-healthy",
            "slide_index": 0,
            "dwell_ms": 2000,
        },
        headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": "cb-healthy-target"},
    )
    assert r_other_target.status_code == 201
    assert r_other_target.json()["status"] == "DELIVERED"

    # Per-tenant isolation: tenant B hitting the SAME target URL is unaffected (201)
    r_other_tenant = client.post(
        f"{BASE}/{deck_b}/dispatch",
        json={"viewer_session_id": "vs-b", "slide_index": 0, "dwell_ms": 2000},
        headers={"Authorization": f"Bearer {tok_b}", "Idempotency-Key": "cb-tenant-b"},
    )
    assert r_other_tenant.status_code == 201
    assert r_other_tenant.json()["status"] == "DELIVERED"


def test_f07_degraded_isolation_rbac_idor_and_cascading_delete(tmp_path) -> None:
    client, maker = _make_client(tmp_path)

    # 401 on missing credentials or spoofed headers
    assert client.get(BASE, headers={"x-tenant-id": "tenant-a", "x-actor-roles": "admin"}).status_code == 401

    tok_a_viewer = issue_signed_bearer_token(actor_id="v1", tenant_id="tenant-a", roles=["viewer"])
    tok_a_editor = issue_signed_bearer_token(actor_id="e1", tenant_id="tenant-a", roles=["editor"])
    tok_a_admin = issue_signed_bearer_token(actor_id="a1", tenant_id="tenant-a", roles=["admin"])
    tok_b_admin = issue_signed_bearer_token(actor_id="b1", tenant_id="tenant-b", roles=["admin"])

    # 403 viewer write downgrade & tenant header mismatch
    assert client.post(
        BASE,
        json=_valid_deck_payload(),
        headers={"Authorization": f"Bearer {tok_a_viewer}", "Idempotency-Key": "k-v1"},
    ).status_code == 403
    assert client.get(
        BASE,
        headers={"Authorization": f"Bearer {tok_a_admin}", "x-tenant-id": "tenant-b"},
    ).status_code == 403

    # Per-tenant degraded isolation: tenant-a degraded does NOT affect tenant-b
    _F07_SERVICE.set_tenant_degraded("tenant-a", True)
    try:
        ra = client.post(
            BASE,
            json=_valid_deck_payload(),
            headers={"Authorization": f"Bearer {tok_a_editor}", "Idempotency-Key": "k-deg-a"},
        )
        rb = client.post(
            BASE,
            json=_valid_deck_payload(),
            headers={"Authorization": f"Bearer {tok_b_admin}", "Idempotency-Key": "k-deg-b"},
        )
        assert ra.status_code == 201
        assert ra.json()["degraded_fallback_used"] is True
        assert ra.json()["status"] == "DEGRADED_FALLBACK"
        assert rb.status_code == 201
        assert rb.json()["degraded_fallback_used"] is False
        assert rb.json()["status"] == "PUBLISHED"
    finally:
        _F07_SERVICE.set_tenant_degraded("tenant-a", False)

    deck_id = ra.json()["deck_id"]

    # Enqueue a child delivery on deck_id so cascading delete can be verified
    r_dlv = client.post(
        f"{BASE}/{deck_id}/dispatch",
        json={"viewer_session_id": "v-del", "slide_index": 0, "dwell_ms": 1200},
        headers={"Authorization": f"Bearer {tok_a_editor}", "Idempotency-Key": "dlv-before-del"},
    )
    assert r_dlv.status_code == 201

    # 403 editor attempting admin DELETE
    assert client.delete(
        f"{BASE}/{deck_id}",
        headers={"Authorization": f"Bearer {tok_a_editor}"},
    ).status_code == 403

    # 404 cross-tenant IDOR blocked for GET, PATCH, dispatch, stream, DELETE
    assert client.get(f"{BASE}/{deck_id}", headers={"Authorization": f"Bearer {tok_b_admin}"}).status_code == 404
    assert client.patch(
        f"{BASE}/{deck_id}",
        json={"expected_version": 1, "title": "Hijack"},
        headers={"Authorization": f"Bearer {tok_b_admin}"},
    ).status_code == 404
    assert client.post(
        f"{BASE}/{deck_id}/dispatch",
        json={"viewer_session_id": "v-idor", "slide_index": 0, "dwell_ms": 100},
        headers={"Authorization": f"Bearer {tok_b_admin}", "Idempotency-Key": "idor-dlv"},
    ).status_code == 404
    assert client.get(f"{BASE}/{deck_id}/stream", headers={"Authorization": f"Bearer {tok_b_admin}"}).status_code == 404
    assert client.delete(f"{BASE}/{deck_id}", headers={"Authorization": f"Bearer {tok_b_admin}"}).status_code == 404

    # Cascading delete removes both primary state row and child delivery rows
    r_del = client.delete(f"{BASE}/{deck_id}", headers={"Authorization": f"Bearer {tok_a_admin}"})
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True
    assert r_del.json()["purged_deliveries"] == 1
    assert client.get(f"{BASE}/{deck_id}", headers={"Authorization": f"Bearer {tok_a_admin}"}).status_code == 404

    async def _verify_purged() -> tuple[int, int]:
        async with maker() as session:
            states = (
                await session.execute(select(RjGammaCoreF07State).where(RjGammaCoreF07State.id == deck_id))
            ).scalars().all()
            deliveries = (
                await session.execute(
                    select(RjGammaCoreF07Delivery).where(RjGammaCoreF07Delivery.deck_id == deck_id)
                )
            ).scalars().all()
            return len(states), len(deliveries)

    assert asyncio.run(_verify_purged()) == (0, 0)
