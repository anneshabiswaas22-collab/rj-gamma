"""Comprehensive positive & negative regression tests for R30-F20 (Stripe/Usage Metering & Self-Serve Billing)."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from api.v2.r30_batch4.r30_f20_router import API_V2_R30_F20_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch4.r30_f20_billing_metering import (
    EVENT_TYPE,
    F20_CIRCUIT_BREAKER,
    F20_RATE_LIMITER,
    SCHEMA_VERSION,
    build_stripe_signature_header,
    verify_stripe_webhook_signature,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f20_billing_metering import (  # noqa: F401
    RjGammaBillingEntitlementF20,
    RjGammaBillingUsageLedgerF20,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/stripe-usage-metering-self-serve-billing"


@pytest.fixture()
def f20_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f20-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f20-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_STRIPE_WEBHOOK_SECRET", "whsec_test_f20_secret_0123456789abcdef")
    F20_RATE_LIMITER.reset()
    F20_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f20_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F20_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f20_auth_rbac_and_missing_idempotency(f20_client: TestClient) -> None:
    res = f20_client.post(BASE_URL, json={"plan_tier": "starter"})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer = f20_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="i1"),
        json={"plan_tier": "starter"},
    )
    assert viewer.status_code == 403

    missing_idem = f20_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"plan_tier": "starter"},
    )
    assert missing_idem.status_code == 400


def test_f20_idempotency_quota_enforcement_and_usage_ledger(f20_client: TestClient) -> None:
    payload = {"plan_tier": "free", "monthly_quota": 100, "hard_cap_enabled": True}
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f20-001")

    created = f20_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["monthly_quota"] == 100
    assert body["checksum_valid"] is True
    assert body["entitlement_sla_ok"] is True
    ent_id = body["entitlement_id"]

    replay = f20_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f20_client.post(BASE_URL, headers=headers, json={**payload, "plan_tier": "pro"})
    assert conflict.status_code == 409

    usage_payload = {
        "meter_name": "deck_generations",
        "quantity": 60,
        "unit_price_cents": 5,
        "idempotency_event_id": "evt-usage-001",
    }
    rec1 = f20_client.post(
        f"{BASE_URL}/{ent_id}/record-usage",
        headers=_auth_headers("tenant-a", role="editor"),
        json=usage_payload,
    )
    assert rec1.status_code == 201
    assert rec1.json()["entitlement"]["used_units"] == 60
    assert rec1.json()["usage_event"]["line_total_cents"] == 300

    rec1_replay = f20_client.post(
        f"{BASE_URL}/{ent_id}/record-usage",
        headers=_auth_headers("tenant-a", role="editor"),
        json=usage_payload,
    )
    assert rec1_replay.status_code == 200
    assert rec1_replay.headers["x-idempotent-replayed"] == "true"
    assert rec1_replay.json()["entitlement"]["used_units"] == 60

    over_cap = f20_client.post(
        f"{BASE_URL}/{ent_id}/record-usage",
        headers=_auth_headers("tenant-a", role="editor"),
        json={
            "meter_name": "deck_generations",
            "quantity": 50,
            "idempotency_event_id": "evt-usage-overflow",
        },
    )
    assert over_cap.status_code == 402
    assert over_cap.json()["code"] == "quota_exceeded"

    usage_summary = f20_client.get(
        f"{BASE_URL}/{ent_id}/usage",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert usage_summary.status_code == 200
    assert usage_summary.json()["total_units"] == 60
    assert usage_summary.json()["total_cost_cents"] == 300
    assert usage_summary.json()["event_count"] == 1


def test_f20_stripe_signature_helper() -> None:
    raw = json.dumps({"event": "invoice.paid", "amount": 4900}).encode()
    secret = b"whsec_unit_test_secret_1234567890"
    now_ts = int(time.time())
    sig_header = build_stripe_signature_header(raw, webhook_secret=secret, timestamp=now_ts)

    ok, msg = verify_stripe_webhook_signature(
        raw,
        sig_header,
        webhook_secret=secret,
        now_timestamp=now_ts,
    )
    assert ok is True
    assert msg == "ok"

    bad_ok, _ = verify_stripe_webhook_signature(
        raw,
        "t=100,v1=deadbeef",
        webhook_secret=secret,
        now_timestamp=now_ts,
    )
    assert bad_ok is False


def test_f20_lifecycle_idor_optimistic_lock_sse_delete_and_rate_limit(f20_client: TestClient) -> None:
    created = f20_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f20-life"),
        json={"plan_tier": "starter"},
    )
    assert created.status_code == 201
    ent_id = created.json()["entitlement_id"]

    rec = f20_client.post(
        f"{BASE_URL}/{ent_id}/record-usage",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"meter_name": "api_calls", "quantity": 10, "idempotency_event_id": "evt-life-1"},
    )
    assert rec.status_code == 201

    assert (
        f20_client.get(f"{BASE_URL}/{ent_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code
        == 404
    )
    assert (
        f20_client.patch(
            f"{BASE_URL}/{ent_id}",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 99, "plan_tier": "pro"},
        ).status_code
        == 409
    )

    patched = f20_client.patch(
        f"{BASE_URL}/{ent_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 2, "plan_tier": "pro"},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 3
    assert patched.json()["plan_tier"] == "pro"
    assert patched.json()["checksum_valid"] is True

    sse = f20_client.get(
        f"{BASE_URL}/{ent_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    assert (
        f20_client.delete(f"{BASE_URL}/{ent_id}", headers=_auth_headers("tenant-a", role="editor")).status_code
        == 403
    )
    deleted = f20_client.delete(
        f"{BASE_URL}/{ent_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.json()["usage_ledger_preserved"] is True
    assert deleted.json()["usage_event_count"] == 1

    preserved = f20_client.get(
        f"{BASE_URL}/{ent_id}/usage",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert preserved.status_code == 200
    assert preserved.json()["is_deleted"] is True
    assert preserved.json()["event_count"] == 1

    F20_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f20_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={"plan_tier": "free"},
    )
    assert rl.status_code == 429
