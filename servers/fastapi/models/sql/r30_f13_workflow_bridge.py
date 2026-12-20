"""Layer 1 SQLModel entities for R30-F13 (R03 CloudEvents & Durable Workflow Bridge)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCloudeventsOutboxF13(SQLModel, table=True):
    """Primary transactional outbox entity for R30-F13."""

    __tablename__ = "rj_gamma_cloudevents_outbox_f13"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f13_tenant_idem"),
        Index("ix_f13_outbox_tenant_status", "tenant_id", "status"),
        Index("ix_f13_outbox_tenant_workflow", "tenant_id", "workflow_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="PENDING", max_length=32)
    version: int = Field(default=1)
    workflow_id: str = Field(max_length=128)
    target_url: str = Field(max_length=1024)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaWorkflowBridgeF13(SQLModel, table=True):
    """Child delivery attempt and CloudEvents bridge record for R30-F13."""

    __tablename__ = "rj_gamma_workflow_bridges_f13"
    __table_args__ = (
        UniqueConstraint("outbox_id", "delivery_seq", name="uq_f13_bridge_outbox_seq"),
        Index("ix_f13_bridge_tenant_outbox", "tenant_id", "outbox_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    outbox_id: str = Field(index=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    delivery_seq: int = Field(default=1)
    attempt_count: int = Field(default=0)
    next_retry_at: str | None = Field(default=None, max_length=40)
    dlq_reason: str | None = Field(default=None, max_length=512)
    cloudevent_json: str
    created_at: str = Field(max_length=40)
