"""Layer 1 SQLModel entities for R30-F26 (R25 Branded Email Edge & Inbound Reply Pipe)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCommsDeliveryLogF26(SQLModel, table=True):
    """Normalized tenant branded email delivery record for R30-F26."""

    __tablename__ = "rj_gamma_comms_delivery_log_f26"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f26_tenant_idem"),
        Index("ix_f26_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    status: str = Field(default="QUEUED", max_length=32)
    version: int = Field(default=1)
    sender_domain: str = Field(max_length=255)
    recipient_email: str = Field(max_length=320)
    subject: str = Field(max_length=512)
    dkim_signature: str = Field(max_length=256)
    mta_sts_mode: str = Field(default="enforce", max_length=32)
    reply_to_token: str = Field(max_length=256)
    payload_json: str
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaCommsReplyEventF26(SQLModel, table=True):
    """Inbound reply verification event linked to a delivery log record."""

    __tablename__ = "rj_gamma_comms_reply_events_f26"
    __table_args__ = (
        Index("ix_f26_reply_tenant_delivery", "tenant_id", "delivery_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    delivery_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    sender_email: str = Field(max_length=320)
    body_hash: str = Field(max_length=64)
    dkim_verified: bool = Field(default=False)
    created_at: str = Field(max_length=40)
