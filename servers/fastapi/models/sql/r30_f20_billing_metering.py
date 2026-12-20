"""Layer 1 SQLModel entities for R30-F20 (Stripe/Usage Metering & Self-Serve Billing)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaBillingEntitlementF20(SQLModel, table=True):
    """Normalized tenant billing entitlement & quota record for R30-F20."""

    __tablename__ = "rj_gamma_billing_entitlements_f20"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f20_tenant_idem"),
        Index("ix_f20_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    plan_tier: str = Field(max_length=32)
    monthly_quota: int = Field(default=1000)
    used_units: int = Field(default=0)
    is_deleted: bool = Field(default=False)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaBillingUsageLedgerF20(SQLModel, table=True):
    """Immutable windowed usage metering ledger (preserved across DELETE)."""

    __tablename__ = "rj_gamma_billing_usage_ledger_f20"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_event_id", name="uq_f20_usage_tenant_event"),
        Index("ix_f20_usage_tenant_ent", "tenant_id", "entitlement_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    entitlement_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    meter_name: str = Field(max_length=128)
    quantity: int = Field(default=0)
    unit_price_cents: int = Field(default=0)
    idempotency_event_id: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
