import json
import os
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.auth.principal import principal_from_request
from models.sql.billing import BillingPlan
from services.billing_service import (
    build_checkout_payload,
    consume_credits,
    ensure_default_plans,
    ensure_user_billing_initialized,
    get_generation_credit_cost,
    get_user_credit_balance,
    grant_credits_idempotent,
    list_user_ledger,
    verify_razorpay_signature,
    verify_stripe_signature,
)
from services.database import get_async_session


API_V1_BILLING_ROUTER = APIRouter(prefix="/api/v1/billing", tags=["Billing"])


class CheckoutRequest(BaseModel):
    plan_slug: str
    provider: Literal["razorpay", "stripe"] = "razorpay"


def require_credits(cost: Optional[int] = None, reason: str = "presentation_generate"):
    """FastAPI dependency that enforces and deducts credits for paid actions."""

    async def _dependency(
        request: Request,
        session: AsyncSession = Depends(get_async_session),
    ) -> int:
        principal = principal_from_request(request)
        required = get_generation_credit_cost() if cost is None else cost
        return await consume_credits(
            session=session,
            user_id=principal.user_id,
            cost=required,
            reason=reason,
            metadata={"path": request.url.path},
        )

    return _dependency


@API_V1_BILLING_ROUTER.get("/plans")
async def get_billing_plans(
    session: AsyncSession = Depends(get_async_session),
):
    plans = await ensure_default_plans(session)
    return {
        "plans": [
            {
                "slug": plan.slug,
                "name": plan.name,
                "monthly_credits": plan.monthly_credits,
                "price_inr": plan.price_inr,
                "price_usd": plan.price_usd,
            }
            for plan in plans
        ]
    }


@API_V1_BILLING_ROUTER.get("/status")
async def get_billing_status(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
):
    principal = principal_from_request(request)
    await ensure_default_plans(session)
    subscription = await ensure_user_billing_initialized(session, principal.user_id)
    balance = await get_user_credit_balance(session, principal.user_id)
    return {
        "user_id": str(principal.user_id),
        "plan_slug": subscription.plan_slug,
        "provider": subscription.provider,
        "status": subscription.status,
        "credit_balance": balance,
        "generation_credit_cost": get_generation_credit_cost(),
    }


@API_V1_BILLING_ROUTER.get("/ledger")
async def get_billing_ledger(
    request: Request,
    limit: int = 50,
    session: AsyncSession = Depends(get_async_session),
):
    principal = principal_from_request(request)
    entries = await list_user_ledger(session, principal.user_id, limit=limit)
    return {
        "entries": [
            {
                "id": str(entry.id),
                "delta": entry.delta,
                "reason": entry.reason,
                "external_event_id": entry.external_event_id,
                "metadata": entry.metadata_json,
                "created_at": entry.created_at.isoformat(),
            }
            for entry in entries
        ]
    }


@API_V1_BILLING_ROUTER.post("/checkout")
async def create_checkout(
    payload: CheckoutRequest,
    request: Request,
    session: AsyncSession = Depends(get_async_session),
):
    principal = principal_from_request(request)
    await ensure_default_plans(session)
    plan = await session.scalar(
        select(BillingPlan).where(
            BillingPlan.slug == payload.plan_slug, BillingPlan.is_active.is_(True)
        )
    )
    if plan is None or plan.slug == "free":
        raise HTTPException(status_code=404, detail="Paid billing plan not found")
    return build_checkout_payload(payload.provider, plan, principal.user_id)


@API_V1_BILLING_ROUTER.post("/webhooks/razorpay")
async def handle_razorpay_webhook(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
):
    secret = (os.getenv("RAZORPAY_WEBHOOK_SECRET") or "").strip()
    raw_body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not verify_razorpay_signature(raw_body, signature, secret):
        raise HTTPException(status_code=400, detail="Invalid Razorpay webhook signature")

    event = json.loads(raw_body.decode("utf-8"))
    event_id = str(
        request.headers.get("X-Razorpay-Event-Id")
        or event.get("id")
        or event.get("payload", {}).get("payment", {}).get("entity", {}).get("id")
        or ""
    ).strip()
    notes = (
        event.get("payload", {})
        .get("payment", {})
        .get("entity", {})
        .get("notes", {})
    )
    user_id_raw = notes.get("user_id")
    plan_slug = notes.get("plan_slug", "pro")
    if not event_id or not user_id_raw:
        raise HTTPException(status_code=400, detail="Missing event_id or user_id in Razorpay payload")

    await ensure_default_plans(session)
    plan = await session.scalar(
        select(BillingPlan).where(BillingPlan.slug == plan_slug)
    )
    credits = plan.monthly_credits if plan else 300
    applied, balance = await grant_credits_idempotent(
        session=session,
        user_id=uuid.UUID(str(user_id_raw)),
        credits=credits,
        reason="razorpay_checkout",
        external_event_id=f"razorpay:{event_id}",
        plan_slug=plan_slug,
        provider="razorpay",
        metadata={"event": event.get("event")},
    )
    return {"ok": True, "applied": applied, "credit_balance": balance}


@API_V1_BILLING_ROUTER.post("/webhooks/stripe")
async def handle_stripe_webhook(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
):
    secret = (os.getenv("STRIPE_WEBHOOK_SECRET") or "").strip()
    raw_body = await request.body()
    sig_header = request.headers.get("Stripe-Signature", "")
    if not verify_stripe_signature(raw_body, sig_header, secret):
        raise HTTPException(status_code=400, detail="Invalid Stripe webhook signature")

    event = json.loads(raw_body.decode("utf-8"))
    event_id = str(event.get("id") or "").strip()
    obj = event.get("data", {}).get("object", {})
    metadata = obj.get("metadata", {})
    user_id_raw = metadata.get("user_id")
    plan_slug = metadata.get("plan_slug", "pro")
    if not event_id or not user_id_raw:
        raise HTTPException(status_code=400, detail="Missing event id or user_id in Stripe payload")

    await ensure_default_plans(session)
    plan = await session.scalar(
        select(BillingPlan).where(BillingPlan.slug == plan_slug)
    )
    credits = plan.monthly_credits if plan else 300
    applied, balance = await grant_credits_idempotent(
        session=session,
        user_id=uuid.UUID(str(user_id_raw)),
        credits=credits,
        reason="stripe_checkout",
        external_event_id=f"stripe:{event_id}",
        plan_slug=plan_slug,
        provider="stripe",
        external_subscription_id=obj.get("subscription"),
        metadata={"type": event.get("type")},
    )
    return {"ok": True, "applied": applied, "credit_balance": balance}
