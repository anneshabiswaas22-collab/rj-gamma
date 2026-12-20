"""Layer 2 core domain service for R30-F20 (Stripe/Usage Metering & Self-Serve Billing).

Implements:
- Tiered plan quota enforcement (returns 402 quota_exceeded when hard cap is reached).
- Windowed usage metering aggregation with immutable usage ledger (preserved across DELETE).
- Stripe webhook HMAC-SHA256 signature verification (`t=...,v1=...` via hmac.compare_digest).
- Sub-10ms entitlement check SLA measurement.
- Idempotent creation, optimistic locking, tamper-evident HMAC audit checksums, and CloudEvents 1.0.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f20_billing_metering import (
    RjGammaBillingEntitlementF20,
    RjGammaBillingUsageLedgerF20,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

EVENT_TYPE = "com.atelier.r30.stripe_usage_metering_self_serve_billing.v1"
SCHEMA_VERSION = "contracts.telemetry.otel.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/stripe-usage-metering-self-serve-billing"

ENTITLEMENT_SLA_MS = 10.0

PlanTier = Literal["free", "starter", "pro", "enterprise"]
EntitlementStatus = Literal["ACTIVE", "PAST_DUE", "SUSPENDED", "DELETED"]

PLAN_TIER_CONFIG: dict[str, dict[str, int]] = {
    "free": {"monthly_quota": 1_000, "default_unit_price_cents": 0},
    "starter": {"monthly_quota": 25_000, "default_unit_price_cents": 2},
    "pro": {"monthly_quota": 250_000, "default_unit_price_cents": 1},
    "enterprise": {"monthly_quota": 2_000_000, "default_unit_price_cents": 1},
}

F20_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F20_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)


class F20DomainError(Exception):
    """Structured domain error for R30-F20."""

    def __init__(
        self,
        http_status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.details = details or {}


class EntitlementCreateRequest(BaseModel):
    """Validated request body for creating a billing entitlement."""

    model_config = ConfigDict(extra="forbid")

    plan_tier: PlanTier = "starter"
    monthly_quota: int | None = Field(default=None, ge=1, le=100_000_000)
    stripe_customer_id: str | None = Field(default=None, max_length=128)
    stripe_subscription_id: str | None = Field(default=None, max_length=128)
    hard_cap_enabled: bool = True
    billing_currency: str = Field(default="usd", min_length=3, max_length=3)
    metadata: dict[str, Any] = Field(default_factory=dict)


class EntitlementPatchRequest(BaseModel):
    """Validated request body for optimistic-locked entitlement updates."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    plan_tier: PlanTier | None = None
    monthly_quota: int | None = Field(default=None, ge=1, le=100_000_000)
    status: Literal["ACTIVE", "PAST_DUE", "SUSPENDED"] | None = None
    hard_cap_enabled: bool | None = None


class UsageRecordRequest(BaseModel):
    """Validated request body for recording an immutable metered usage event."""

    model_config = ConfigDict(extra="forbid")

    meter_name: str = Field(min_length=1, max_length=128)
    quantity: int = Field(ge=1, le=10_000_000)
    unit_price_cents: int | None = Field(default=None, ge=0, le=10_000_000)
    idempotency_event_id: str = Field(min_length=1, max_length=128)
    stripe_signature: str | None = Field(default=None, max_length=512)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _compute_request_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


def _compute_audit_checksum(
    *,
    entitlement_id: str,
    tenant_id: str,
    status: str,
    version: int,
    plan_tier: str,
    monthly_quota: int,
    used_units: int,
    payload_json: str,
) -> str:
    secret = get_validated_signing_secret(
        "RJ_GAMMA_BILLING_SIGNING_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )
    material = _canonical_json(
        {
            "id": entitlement_id,
            "tenant_id": tenant_id,
            "status": status,
            "version": version,
            "plan_tier": plan_tier,
            "monthly_quota": monthly_quota,
            "used_units": used_units,
            "payload_json": payload_json,
        }
    )
    return hmac.new(secret, material.encode(), hashlib.sha256).hexdigest()


def verify_stripe_webhook_signature(
    payload_bytes: bytes,
    signature_header: str,
    *,
    webhook_secret: bytes | None = None,
    tolerance_seconds: int = 300,
    now_timestamp: int | None = None,
) -> tuple[bool, str]:
    """Verify a Stripe webhook HMAC-SHA256 signature header (`t=...,v1=...`).

    Uses `hmac.compare_digest` for constant-time signature validation.
    """
    if not signature_header or not signature_header.strip():
        return False, "Missing Stripe-Signature header."

    timestamp_str = ""
    signatures_v1: list[str] = []
    for part in signature_header.split(","):
        if "=" not in part:
            continue
        key, value = part.strip().split("=", 1)
        if key == "t":
            timestamp_str = value.strip()
        elif key == "v1" and value.strip():
            signatures_v1.append(value.strip())

    if not timestamp_str or not signatures_v1:
        return False, "Malformed Stripe-Signature header."

    try:
        signed_ts = int(timestamp_str)
    except ValueError:
        return False, "Invalid Stripe-Signature timestamp."

    current_ts = int(time.time()) if now_timestamp is None else now_timestamp
    if tolerance_seconds >= 0 and abs(current_ts - signed_ts) > tolerance_seconds:
        return False, "Stripe-Signature timestamp outside tolerance window."

    secret = webhook_secret or get_validated_signing_secret(
        "RJ_GAMMA_STRIPE_WEBHOOK_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )
    signed_payload = f"{timestamp_str}.".encode() + payload_bytes
    expected_sig = hmac.new(secret, signed_payload, hashlib.sha256).hexdigest()

    for candidate in signatures_v1:
        if hmac.compare_digest(expected_sig, candidate):
            return True, "ok"
    return False, "Stripe-Signature verification failed."


def build_stripe_signature_header(
    payload_bytes: bytes,
    *,
    webhook_secret: bytes | None = None,
    timestamp: int | None = None,
) -> str:
    """Build a valid Stripe-Signature (`t=...,v1=...`) header for verification tests."""
    ts = int(time.time()) if timestamp is None else timestamp
    secret = webhook_secret or get_validated_signing_secret(
        "RJ_GAMMA_STRIPE_WEBHOOK_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )
    signed_payload = f"{ts}.".encode() + payload_bytes
    sig = hmac.new(secret, signed_payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def _serialize_entitlement(
    row: RjGammaBillingEntitlementF20,
    *,
    entitlement_check_ms: float = 0.0,
) -> dict[str, Any]:
    expected_checksum = _compute_audit_checksum(
        entitlement_id=row.id,
        tenant_id=row.tenant_id,
        status=row.status,
        version=row.version,
        plan_tier=row.plan_tier,
        monthly_quota=row.monthly_quota,
        used_units=row.used_units,
        payload_json=row.payload_json,
    )
    checksum_valid = hmac.compare_digest(expected_checksum, row.audit_checksum)
    payload_obj = json.loads(row.payload_json)
    remaining_units = max(0, row.monthly_quota - row.used_units)
    utilization_pct = round((row.used_units / max(row.monthly_quota, 1)) * 100.0, 2)
    check_ms = round(entitlement_check_ms, 3)

    data = {
        "schema_version": SCHEMA_VERSION,
        "entitlement_id": row.id,
        "tenant_id": row.tenant_id,
        "status": row.status,
        "version": row.version,
        "plan_tier": row.plan_tier,
        "monthly_quota": row.monthly_quota,
        "used_units": row.used_units,
        "remaining_units": remaining_units,
        "utilization_pct": utilization_pct,
        "hard_cap_enabled": bool(payload_obj.get("hard_cap_enabled", True)),
        "billing_currency": str(payload_obj.get("billing_currency", "usd")),
        "stripe_customer_id": payload_obj.get("stripe_customer_id"),
        "stripe_subscription_id": payload_obj.get("stripe_subscription_id"),
        "entitlement_check_ms": check_ms,
        "entitlement_sla_ok": check_ms < ENTITLEMENT_SLA_MS,
        "audit_checksum": row.audit_checksum,
        "checksum_valid": checksum_valid,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    cloudevent = build_cloudevent(
        event_type=EVENT_TYPE,
        source=EVENT_SOURCE,
        subject=row.id,
        tenant_id=row.tenant_id,
        data=data,
    )
    return {**data, "cloudevent": cloudevent}


def _serialize_usage_row(row: RjGammaBillingUsageLedgerF20) -> dict[str, Any]:
    return {
        "id": row.id,
        "entitlement_id": row.entitlement_id,
        "tenant_id": row.tenant_id,
        "meter_name": row.meter_name,
        "quantity": row.quantity,
        "unit_price_cents": row.unit_price_cents,
        "line_total_cents": row.quantity * row.unit_price_cents,
        "idempotency_event_id": row.idempotency_event_id,
        "created_at": row.created_at,
    }


class BillingMeteringService:
    """Production service for R30-F20 billing entitlements and usage metering."""

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: EntitlementCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        if F20_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F20DomainError(
                503,
                "R30_CIRCUIT_OPEN",
                "Billing metering circuit breaker is temporarily open for this tenant.",
            )

        tier_cfg = PLAN_TIER_CONFIG[req.plan_tier]
        resolved_quota = req.monthly_quota if req.monthly_quota is not None else tier_cfg["monthly_quota"]
        req_payload = {
            "plan_tier": req.plan_tier,
            "monthly_quota": resolved_quota,
            "stripe_customer_id": req.stripe_customer_id,
            "stripe_subscription_id": req.stripe_subscription_id,
            "hard_cap_enabled": req.hard_cap_enabled,
            "billing_currency": req.billing_currency.lower(),
            "metadata": req.metadata,
        }
        req_hash = _compute_request_hash(req_payload)

        existing = (
            await session.execute(
                select(RjGammaBillingEntitlementF20).where(
                    RjGammaBillingEntitlementF20.tenant_id == tenant_id,
                    RjGammaBillingEntitlementF20.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()

        if existing is not None:
            if existing.request_hash != req_hash:
                raise F20DomainError(
                    409,
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key was already used with a different request payload.",
                )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return _serialize_entitlement(existing, entitlement_check_ms=elapsed_ms), False

        now_iso = _utc_now_iso()
        ent_id = f"ent_{uuid.uuid4().hex[:20]}"
        payload_json = _canonical_json(req_payload)
        checksum = _compute_audit_checksum(
            entitlement_id=ent_id,
            tenant_id=tenant_id,
            status="ACTIVE",
            version=1,
            plan_tier=req.plan_tier,
            monthly_quota=resolved_quota,
            used_units=0,
            payload_json=payload_json,
        )
        row = RjGammaBillingEntitlementF20(
            id=ent_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status="ACTIVE",
            version=1,
            plan_tier=req.plan_tier,
            monthly_quota=resolved_quota,
            used_units=0,
            is_deleted=False,
            payload_json=payload_json,
            audit_checksum=checksum,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        F20_CIRCUIT_BREAKER.record_success(tenant_id)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_entitlement(row, entitlement_check_ms=elapsed_ms), True

    async def list_entitlements(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        started = time.perf_counter()
        rows = (
            await session.execute(
                select(RjGammaBillingEntitlementF20)
                .where(
                    RjGammaBillingEntitlementF20.tenant_id == tenant_id,
                    RjGammaBillingEntitlementF20.is_deleted.is_(False),
                )
                .order_by(RjGammaBillingEntitlementF20.created_at.desc())
            )
        ).scalars().all()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return [_serialize_entitlement(r, entitlement_check_ms=elapsed_ms) for r in rows]

    async def _get_active_row(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        entitlement_id: str,
    ) -> RjGammaBillingEntitlementF20:
        row = (
            await session.execute(
                select(RjGammaBillingEntitlementF20).where(
                    RjGammaBillingEntitlementF20.id == entitlement_id,
                    RjGammaBillingEntitlementF20.tenant_id == tenant_id,
                    RjGammaBillingEntitlementF20.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F20DomainError(
                404,
                "R30_ENTITLEMENT_NOT_FOUND",
                "Billing entitlement not found for this tenant.",
            )
        return row

    async def get_entitlement(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        entitlement_id: str,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_active_row(
            session=session,
            tenant_id=tenant_id,
            entitlement_id=entitlement_id,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_entitlement(row, entitlement_check_ms=elapsed_ms)

    async def patch_entitlement(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        entitlement_id: str,
        req: EntitlementPatchRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_active_row(
            session=session,
            tenant_id=tenant_id,
            entitlement_id=entitlement_id,
        )
        if row.version != req.expected_version:
            raise F20DomainError(
                409,
                "R30_OPTIMISTIC_LOCK_CONFLICT",
                "Entitlement version mismatch; reload and retry.",
                {"expected_version": req.expected_version, "current_version": row.version},
            )

        payload_obj = json.loads(row.payload_json)
        new_tier = req.plan_tier or row.plan_tier
        tier_cfg = PLAN_TIER_CONFIG[new_tier]
        if req.monthly_quota is not None:
            new_quota = req.monthly_quota
        elif req.plan_tier is not None:
            new_quota = tier_cfg["monthly_quota"]
        else:
            new_quota = row.monthly_quota

        new_status = req.status or row.status
        if req.hard_cap_enabled is not None:
            payload_obj["hard_cap_enabled"] = req.hard_cap_enabled
        payload_obj["plan_tier"] = new_tier
        payload_obj["monthly_quota"] = new_quota

        row.plan_tier = new_tier
        row.monthly_quota = new_quota
        row.status = new_status
        row.version += 1
        row.payload_json = _canonical_json(payload_obj)
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            entitlement_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            plan_tier=row.plan_tier,
            monthly_quota=row.monthly_quota,
            used_units=row.used_units,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_entitlement(row, entitlement_check_ms=elapsed_ms)

    async def record_usage(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        entitlement_id: str,
        req: UsageRecordRequest,
        raw_body_bytes: bytes | None = None,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        if req.stripe_signature is not None:
            ok, reason = verify_stripe_webhook_signature(
                raw_body_bytes or b"",
                req.stripe_signature,
            )
            if not ok:
                F20_CIRCUIT_BREAKER.record_failure(tenant_id)
                raise F20DomainError(401, "R30_INVALID_STRIPE_SIGNATURE", reason)

        row = await self._get_active_row(
            session=session,
            tenant_id=tenant_id,
            entitlement_id=entitlement_id,
        )
        if row.status == "SUSPENDED":
            raise F20DomainError(
                402,
                "quota_exceeded",
                "Entitlement is suspended; usage recording is blocked.",
            )

        existing_evt = (
            await session.execute(
                select(RjGammaBillingUsageLedgerF20).where(
                    RjGammaBillingUsageLedgerF20.tenant_id == tenant_id,
                    RjGammaBillingUsageLedgerF20.idempotency_event_id == req.idempotency_event_id,
                )
            )
        ).scalar_one_or_none()
        if existing_evt is not None:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            ent_view = _serialize_entitlement(row, entitlement_check_ms=elapsed_ms)
            return {"entitlement": ent_view, "usage_event": _serialize_usage_row(existing_evt)}, False

        payload_obj = json.loads(row.payload_json)
        hard_cap_enabled = bool(payload_obj.get("hard_cap_enabled", True))
        projected_units = row.used_units + req.quantity
        if hard_cap_enabled and projected_units > row.monthly_quota:
            raise F20DomainError(
                402,
                "quota_exceeded",
                "Monthly plan quota exceeded; upgrade plan tier to continue.",
                {
                    "plan_tier": row.plan_tier,
                    "monthly_quota": row.monthly_quota,
                    "used_units": row.used_units,
                    "requested_quantity": req.quantity,
                },
            )

        tier_cfg = PLAN_TIER_CONFIG[row.plan_tier]
        unit_price = (
            req.unit_price_cents
            if req.unit_price_cents is not None
            else tier_cfg["default_unit_price_cents"]
        )
        now_iso = _utc_now_iso()
        usage_row = RjGammaBillingUsageLedgerF20(
            id=f"usg_{uuid.uuid4().hex[:20]}",
            entitlement_id=row.id,
            tenant_id=tenant_id,
            meter_name=req.meter_name,
            quantity=req.quantity,
            unit_price_cents=unit_price,
            idempotency_event_id=req.idempotency_event_id,
            created_at=now_iso,
        )
        row.used_units = projected_units
        row.version += 1
        row.updated_at = now_iso
        row.audit_checksum = _compute_audit_checksum(
            entitlement_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            plan_tier=row.plan_tier,
            monthly_quota=row.monthly_quota,
            used_units=row.used_units,
            payload_json=row.payload_json,
        )
        session.add(usage_row)
        session.add(row)
        await session.commit()
        await session.refresh(usage_row)
        await session.refresh(row)

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        ent_view = _serialize_entitlement(row, entitlement_check_ms=elapsed_ms)
        return {"entitlement": ent_view, "usage_event": _serialize_usage_row(usage_row)}, True

    async def get_usage_summary(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        entitlement_id: str,
        window_start: str | None = None,
        window_end: str | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        ent_row = (
            await session.execute(
                select(RjGammaBillingEntitlementF20).where(
                    RjGammaBillingEntitlementF20.id == entitlement_id,
                    RjGammaBillingEntitlementF20.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if ent_row is None:
            raise F20DomainError(
                404,
                "R30_ENTITLEMENT_NOT_FOUND",
                "Billing entitlement not found for this tenant.",
            )

        query = select(RjGammaBillingUsageLedgerF20).where(
            RjGammaBillingUsageLedgerF20.entitlement_id == entitlement_id,
            RjGammaBillingUsageLedgerF20.tenant_id == tenant_id,
        )
        if window_start:
            query = query.where(RjGammaBillingUsageLedgerF20.created_at >= window_start)
        if window_end:
            query = query.where(RjGammaBillingUsageLedgerF20.created_at <= window_end)
        query = query.order_by(RjGammaBillingUsageLedgerF20.created_at.asc())

        events = (await session.execute(query)).scalars().all()
        by_meter: dict[str, dict[str, int]] = {}
        total_units = 0
        total_cost_cents = 0
        for ev in events:
            total_units += ev.quantity
            line_cents = ev.quantity * ev.unit_price_cents
            total_cost_cents += line_cents
            bucket = by_meter.setdefault(ev.meter_name, {"quantity": 0, "cost_cents": 0, "events": 0})
            bucket["quantity"] += ev.quantity
            bucket["cost_cents"] += line_cents
            bucket["events"] += 1

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "schema_version": SCHEMA_VERSION,
            "entitlement_id": entitlement_id,
            "tenant_id": tenant_id,
            "status": ent_row.status,
            "is_deleted": ent_row.is_deleted,
            "window_start": window_start,
            "window_end": window_end,
            "event_count": len(events),
            "total_units": total_units,
            "total_cost_cents": total_cost_cents,
            "by_meter": by_meter,
            "events": [_serialize_usage_row(ev) for ev in events],
            "entitlement_check_ms": elapsed_ms,
            "entitlement_sla_ok": elapsed_ms < ENTITLEMENT_SLA_MS,
        }

    async def delete_entitlement_preserving_ledger(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        entitlement_id: str,
    ) -> dict[str, Any]:
        row = await self._get_active_row(
            session=session,
            tenant_id=tenant_id,
            entitlement_id=entitlement_id,
        )
        row.is_deleted = True
        row.status = "DELETED"
        row.version += 1
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            entitlement_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            plan_tier=row.plan_tier,
            monthly_quota=row.monthly_quota,
            used_units=row.used_units,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()

        ledger_count = (
            await session.execute(
                select(func.count(RjGammaBillingUsageLedgerF20.id)).where(
                    RjGammaBillingUsageLedgerF20.entitlement_id == entitlement_id,
                    RjGammaBillingUsageLedgerF20.tenant_id == tenant_id,
                )
            )
        ).scalar_one()

        return {
            "schema_version": SCHEMA_VERSION,
            "entitlement_id": entitlement_id,
            "status": "DELETED",
            "usage_ledger_preserved": True,
            "usage_event_count": ledger_count,
        }
