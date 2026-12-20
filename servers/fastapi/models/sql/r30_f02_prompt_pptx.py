"""Layer 1 SQLModel persistence for R30-F02 (Prompt/Doc-to-Editable PPTX Engine)."""

from __future__ import annotations

from sqlalchemy import Column, Index, String, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCoreF02State(SQLModel, table=True):
    """Normalized tenant-scoped state entity for R30-F02."""

    __tablename__ = "rj_gamma_core_f02_state_f02"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_r30_f02_tenant_idem"),
        Index("ix_r30_f02_tenant_cache", "tenant_id", "content_cache_key"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    idempotency_key: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    status: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    version: int = Field(default=1, nullable=False)
    content_cache_key: str = Field(sa_column=Column(String(64), nullable=False, index=True))
    payload_hash: str = Field(sa_column=Column(String(64), nullable=False))
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    audit_checksum: str = Field(sa_column=Column(String(64), nullable=False))
    degraded_fallback_used: bool = Field(default=False, nullable=False)
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
    updated_at: str = Field(sa_column=Column(String(64), nullable=False))


class RjGammaCoreF02UsageLedger(SQLModel, table=True):
    """Immutable per-tenant token/slide usage ledger (DELETE never decrements quota)."""

    __tablename__ = "rj_gamma_core_f02_usage_f02"
    __table_args__ = (Index("ix_r30_f02_usage_tenant", "tenant_id", "resource_id"),)

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    resource_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    tokens_consumed: int = Field(nullable=False)
    slides_compiled: int = Field(nullable=False)
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
