import asyncio
import hashlib
import hmac
import json
import sys
import time
import uuid
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

FASTAPI_ROOT = Path(__file__).resolve().parents[2]
if str(FASTAPI_ROOT) not in sys.path:
    sys.path.insert(0, str(FASTAPI_ROOT))

from api.v1.auth.principal import AuthPrincipal
from api.v1.billing.router import API_V1_BILLING_ROUTER, require_credits
from models.sql.billing import BillingPlan, CreditLedgerEntry, UserSubscription
from models.sql.user import User
from services.billing_service import (
    consume_credits,
    ensure_default_plans,
    get_user_credit_balance,
    grant_credits_idempotent,
    verify_razorpay_signature,
    verify_stripe_signature,
)
from services.database import get_async_session


async def _create_test_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: SQLModel.metadata.create_all(
                sync_conn,
                tables=[
                    User.__table__,
                    BillingPlan.__table__,
                    UserSubscription.__table__,
                    CreditLedgerEntry.__table__,
                ],
            )
        )
    return engine


def test_free_tier_grant_consume_and_402():
    async def _run():
        engine = await _create_test_engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        try:
            async with maker() as session:
                user = User(id=uuid.uuid4(), username="alice", hashed_password="x")
                session.add(user)
                await session.commit()

                plans = await ensure_default_plans(session)
                assert [p.slug for p in plans] == ["free", "pro", "agency"]

                balance = await get_user_credit_balance(session, user.id)
                assert balance == 30

                remaining = await consume_credits(session, user.id, cost=20)
                assert remaining == 10

                with pytest.raises(Exception) as exc_info:
                    await consume_credits(session, user.id, cost=15)
                assert getattr(exc_info.value, "status_code", None) == 402
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_webhook_idempotency_and_signatures():
    async def _run():
        engine = await _create_test_engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        try:
            async with maker() as session:
                user = User(id=uuid.uuid4(), username="bob", hashed_password="x")
                session.add(user)
                await session.commit()

                applied1, bal1 = await grant_credits_idempotent(
                    session=session,
                    user_id=user.id,
                    credits=300,
                    reason="razorpay_checkout",
                    external_event_id="razorpay:evt_123",
                    plan_slug="pro",
                    provider="razorpay",
                )
                applied2, bal2 = await grant_credits_idempotent(
                    session=session,
                    user_id=user.id,
                    credits=300,
                    reason="razorpay_checkout",
                    external_event_id="razorpay:evt_123",
                    plan_slug="pro",
                    provider="razorpay",
                )
                assert applied1 is True
                assert applied2 is False
                assert bal1 == 330
                assert bal2 == 330
        finally:
            await engine.dispose()

    asyncio.run(_run())

    payload = b'{"event":"payment.captured"}'
    secret = "whsec_test_secret"
    rzp_sig = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    assert verify_razorpay_signature(payload, rzp_sig, secret) is True
    assert verify_razorpay_signature(payload, "bad_sig", secret) is False

    now = int(time.time())
    stripe_sig = hmac.new(
        secret.encode(), f"{now}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    assert (
        verify_stripe_signature(
            payload, f"t={now},v1={stripe_sig}", secret, now_timestamp=now
        )
        is True
    )
    assert (
        verify_stripe_signature(
            payload, f"t={now - 1000},v1={stripe_sig}", secret, now_timestamp=now
        )
        is False
    )


def test_billing_endpoints_quota_guard_and_signed_webhooks(monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "rzp_secret_123")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "stripe_secret_123")

    engine = asyncio.run(_create_test_engine())
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    test_user_id = uuid.uuid4()

    async def seed_user():
        async with maker() as session:
            session.add(User(id=test_user_id, username="tester", hashed_password="x"))
            await session.commit()

    asyncio.run(seed_user())

    app = FastAPI()
    app.include_router(API_V1_BILLING_ROUTER)

    @app.post("/api/v1/billing/_test_guarded")
    async def guarded_endpoint(remaining: int = Depends(require_credits(cost=20))):
        return {"remaining": remaining}

    @app.middleware("http")
    async def inject_principal(request: Request, call_next):
        request.state.auth_principal = AuthPrincipal(
            user_id=test_user_id,
            username="tester",
            is_admin=False,
            method="jwt",
        )
        return await call_next(request)

    async def override_session():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = override_session
    client = TestClient(app)

    plans_resp = client.get("/api/v1/billing/plans")
    assert plans_resp.status_code == 200
    assert len(plans_resp.json()["plans"]) == 3

    status_resp = client.get("/api/v1/billing/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["credit_balance"] == 30

    # First guarded call consumes 20 -> 10 remaining
    guard_ok = client.post("/api/v1/billing/_test_guarded")
    assert guard_ok.status_code == 200
    assert guard_ok.json()["remaining"] == 10

    # Second guarded call needs 20 -> returns 402 Payment Required
    guard_402 = client.post("/api/v1/billing/_test_guarded")
    assert guard_402.status_code == 402
    assert guard_402.json()["detail"]["code"] == "insufficient_credits"

    rzp_body = json.dumps(
        {
            "id": "evt_rzp_1",
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_1",
                        "notes": {"user_id": str(test_user_id), "plan_slug": "pro"},
                    }
                }
            },
        }
    ).encode("utf-8")
    rzp_sig = hmac.new(b"rzp_secret_123", rzp_body, hashlib.sha256).hexdigest()
    wh_resp = client.post(
        "/api/v1/billing/webhooks/razorpay",
        content=rzp_body,
        headers={"X-Razorpay-Signature": rzp_sig, "Content-Type": "application/json"},
    )
    assert wh_resp.status_code == 200
    assert wh_resp.json()["applied"] is True
    assert wh_resp.json()["credit_balance"] == 310

    # Duplicate webhook is idempotent
    wh_dup = client.post(
        "/api/v1/billing/webhooks/razorpay",
        content=rzp_body,
        headers={"X-Razorpay-Signature": rzp_sig, "Content-Type": "application/json"},
    )
    assert wh_dup.status_code == 200
    assert wh_dup.json()["applied"] is False
    assert wh_dup.json()["credit_balance"] == 310

    # Invalid Stripe signature is rejected
    bad_stripe = client.post(
        "/api/v1/billing/webhooks/stripe",
        content=b"{}",
        headers={"Stripe-Signature": "t=123,v1=invalid"},
    )
    assert bad_stripe.status_code == 400

    asyncio.run(engine.dispose())
