"""Layer 1 SQLModel persistence for R30-F07 (Interactive Web Deck & Viewer Analytics)."""

from __future__ import annotations

from sqlalchemy import Column, Index, Integer, String, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCoreF07State(SQLModel, table=True):
    """Normalized tenant-scoped web deck & viewer analytics state entity for R30-F07."""

    __tablename__ = "rj_gamma_core_f07_state_f07"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_r30_f07_tenant_idem"),
        Index("ix_r30_f07_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    idempotency_key: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    request_hash: str = Field(sa_column=Column(String(64), nullable=False))
    status: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    version: int = Field(default=1, sa_column=Column(Integer, nullable=False, default=1))
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    audit_checksum: str = Field(sa_column=Column(String(64), nullable=False))
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
    updated_at: str = Field(sa_column=Column(String(64), nullable=False))


class RjGammaCoreF07Delivery(SQLModel, table=True):
    """Durable CloudEvents 1.0 webhook delivery queue for R30-F07 (purged on cascading delete)."""

    __tablename__ = "rj_gamma_core_f07_deliveries"
    __table_args__ = (
        UniqueConstraint("tenant_id", "deck_id", "delivery_key", name="uq_r30_f07_delivery_key"),
        Index("ix_r30_f07_deliv_tenant_deck", "tenant_id", "deck_id"),
        Index("ix_r30_f07_deliv_status", "tenant_id", "status"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    deck_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    delivery_key: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    target_url: str = Field(sa_column=Column(String(1024), nullable=False))
    event_type: str = Field(sa_column=Column(String(128), nullable=False))
    status: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    attempt_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    next_retry_at: str | None = Field(default=None, sa_column=Column(String(64), nullable=True))
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    checksum: str = Field(sa_column=Column(String(64), nullable=False))
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
