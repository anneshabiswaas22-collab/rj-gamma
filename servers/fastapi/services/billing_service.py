import hashlib
import hmac
import os
import time
import uuid
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.sql.billing import BillingPlan, CreditLedgerEntry, UserSubscription
from utils.datetime_utils import get_current_utc_datetime


def get_default_free_credits() -> int:
    try:
        return max(0, int(os.getenv("RJ_GAMMA_FREE_CREDITS", "30")))
    except ValueError:
        return 30


def get_generation_credit_cost() -> int:
    try:
        return max(1, int(os.getenv("RJ_GAMMA_GENERATION_CREDIT_COST", "10")))
    except ValueError:
        return 10


DEFAULT_PLANS: tuple[dict, ...] = (
    {
        "slug": "free",
        "name": "Free",
        "monthly_credits": 30,
        "price_inr": 0,
        "price_usd": 0,
    },
    {
        "slug": "pro",
        "name": "Pro",
        "monthly_credits": 300,
        "price_inr": 999,
        "price_usd": 19,
    },
    {
        "slug": "agency",
        "name": "Agency",
        "monthly_credits": 1500,
        "price_inr": 2999,
        "price_usd": 49,
    },
)


async def ensure_default_plans(session: AsyncSession) -> list[BillingPlan]:
    """Seed default plans idempotently and return all active plans."""
    existing_rows = (await session.scalars(select(BillingPlan))).all()
    existing_by_slug = {plan.slug: plan for plan in existing_rows}

    created = False
    for spec in DEFAULT_PLANS:
        if spec["slug"] not in existing_by_slug:
            plan = BillingPlan(
                slug=spec["slug"],
                name=spec["name"],
                monthly_credits=spec["monthly_credits"],
                price_inr=spec["price_inr"],
                price_usd=spec["price_usd"],
                razorpay_plan_id=os.getenv(
                    f"RAZORPAY_PLAN_{spec['slug'].upper()}_ID"
                ),
                stripe_price_id=os.getenv(
                    f"STRIPE_PRICE_{spec['slug'].upper()}_ID"
                ),
                is_active=True,
            )
            session.add(plan)
            existing_by_slug[plan.slug] = plan
            created = True

    if created:
        await session.commit()

    active_plans = (
        await session.scalars(
            select(BillingPlan)
            .where(BillingPlan.is_active.is_(True))
            .order_by(BillingPlan.price_usd.asc())
        )
    ).all()
    return list(active_plans)


async def ensure_user_billing_initialized(
    session: AsyncSession, user_id: uuid.UUID
) -> UserSubscription:
    """Ensure a user has a subscription record and initial free-tier credits."""
    subscription = await session.scalar(
        select(UserSubscription).where(UserSubscription.user_id == user_id)
    )
    changed = False

    if subscription is None:
        subscription = UserSubscription(
            user_id=user_id,
            plan_slug="free",
            provider="free",
            status="active",
        )
        session.add(subscription)
        changed = True

    grant_event_id = f"free_grant:{user_id}"
    existing_grant = await session.scalar(
        select(CreditLedgerEntry).where(
            CreditLedgerEntry.external_event_id == grant_event_id
        )
    )
    if existing_grant is None:
        free_credits = get_default_free_credits()
        if free_credits > 0:
            session.add(
                CreditLedgerEntry(
                    user_id=user_id,
                    delta=free_credits,
                    reason="free_tier_grant",
                    external_event_id=grant_event_id,
                    metadata_json={"plan_slug": "free"},
                )
            )
            changed = True

    if changed:
        await session.commit()
        await session.refresh(subscription)

    return subscription


async def get_user_credit_balance(
    session: AsyncSession, user_id: uuid.UUID
) -> int:
    """Return the user's current net credit balance."""
    await ensure_user_billing_initialized(session, user_id)
    total = await session.scalar(
        select(func.coalesce(func.sum(CreditLedgerEntry.delta), 0)).where(
            CreditLedgerEntry.user_id == user_id
        )
    )
    return int(total or 0)


async def list_user_ledger(
    session: AsyncSession, user_id: uuid.UUID, limit: int = 50
) -> list[CreditLedgerEntry]:
    """Return recent credit ledger entries for a user."""
    await ensure_user_billing_initialized(session, user_id)
    rows = (
        await session.scalars(
            select(CreditLedgerEntry)
            .where(CreditLedgerEntry.user_id == user_id)
            .order_by(CreditLedgerEntry.created_at.desc())
            .limit(max(1, min(limit, 200)))
        )
    ).all()
    return list(rows)


async def consume_credits(
    session: AsyncSession,
    user_id: uuid.UUID,
    cost: int,
    reason: str = "presentation_generate",
    metadata: Optional[dict] = None,
) -> int:
    """Deduct credits from a user's balance or raise HTTP 402 if insufficient."""
    if cost <= 0:
        return await get_user_credit_balance(session, user_id)

    balance = await get_user_credit_balance(session, user_id)
    if balance < cost:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "insufficient_credits",
                "message": "Not enough credits to complete this action. Please upgrade or top up.",
                "required_credits": cost,
                "available_credits": balance,
            },
        )

    session.add(
        CreditLedgerEntry(
            user_id=user_id,
            delta=-cost,
            reason=reason,
            metadata_json=metadata,
        )
    )
    await session.commit()
    return balance - cost


async def grant_credits_idempotent(
    session: AsyncSession,
    user_id: uuid.UUID,
    credits: int,
    reason: str,
    external_event_id: str,
    plan_slug: Optional[str] = None,
    provider: Optional[str] = None,
    external_subscription_id: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> tuple[bool, int]:
    """Idempotently credit a user account for a verified payment webhook."""
    await ensure_user_billing_initialized(session, user_id)

    existing = await session.scalar(
        select(CreditLedgerEntry).where(
            CreditLedgerEntry.external_event_id == external_event_id
        )
    )
    if existing is not None:
        balance = await get_user_credit_balance(session, user_id)
        return False, balance

    session.add(
        CreditLedgerEntry(
            user_id=user_id,
            delta=credits,
            reason=reason,
            external_event_id=external_event_id,
            metadata_json=metadata,
        )
    )

    if plan_slug:
        subscription = await session.scalar(
            select(UserSubscription).where(UserSubscription.user_id == user_id)
        )
        if subscription is not None:
            subscription.plan_slug = plan_slug
            if provider:
                subscription.provider = provider
            if external_subscription_id:
                subscription.external_subscription_id = external_subscription_id
            subscription.status = "active"
            subscription.updated_at = get_current_utc_datetime()

    await session.commit()
    balance = await get_user_credit_balance(session, user_id)
    return True, balance


def verify_razorpay_signature(
    payload_bytes: bytes, signature: str, secret: str
) -> bool:
    """Verify Razorpay webhook HMAC-SHA256 hex signature."""
    if not signature or not secret:
        return False
    expected = hmac.new(
        secret.encode("utf-8"), payload_bytes, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def verify_stripe_signature(
    payload_bytes: bytes,
    sig_header: str,
    secret: str,
    tolerance_seconds: int = 300,
    now_timestamp: Optional[int] = None,
) -> bool:
    """Verify Stripe-Signature header (`t=<ts>,v1=<hex>`) with replay tolerance."""
    if not sig_header or not secret:
        return False

    timestamp: Optional[int] = None
    signatures: list[str] = []
    for part in sig_header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            continue
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                return False
        elif key == "v1":
            signatures.append(value)

    if timestamp is None or not signatures:
        return False

    current_ts = int(time.time()) if now_timestamp is None else now_timestamp
    if abs(current_ts - timestamp) > tolerance_seconds:
        return False

    signed_payload = f"{timestamp}.".encode("utf-8") + payload_bytes
    expected = hmac.new(
        secret.encode("utf-8"), signed_payload, hashlib.sha256
    ).hexdigest()
    return any(hmac.compare_digest(expected, candidate) for candidate in signatures)


def build_checkout_payload(
    provider: str, plan: BillingPlan, user_id: uuid.UUID
) -> dict:
    """Return structured checkout metadata for Razorpay or Stripe."""
    normalized = provider.strip().lower()
    if normalized == "razorpay":
        key_id = (os.getenv("RAZORPAY_KEY_ID") or "").strip()
        if not key_id:
            raise HTTPException(
                status_code=503,
                detail="Razorpay checkout is not configured (missing RAZORPAY_KEY_ID).",
            )
        return {
            "provider": "razorpay",
            "key_id": key_id,
            "plan_slug": plan.slug,
            "plan_id": plan.razorpay_plan_id,
            "amount_paise": plan.price_inr * 100,
            "currency": "INR",
            "notes": {"user_id": str(user_id), "plan_slug": plan.slug},
        }

    if normalized == "stripe":
        publishable_key = (os.getenv("STRIPE_PUBLISHABLE_KEY") or "").strip()
        if not publishable_key:
            raise HTTPException(
                status_code=503,
                detail="Stripe checkout is not configured (missing STRIPE_PUBLISHABLE_KEY).",
            )
        return {
            "provider": "stripe",
            "publishable_key": publishable_key,
            "plan_slug": plan.slug,
            "price_id": plan.stripe_price_id,
            "amount_cents": plan.price_usd * 100,
            "currency": "USD",
            "metadata": {"user_id": str(user_id), "plan_slug": plan.slug},
        }

    raise HTTPException(
        status_code=400, detail="Unsupported billing provider. Use 'razorpay' or 'stripe'."
    )
