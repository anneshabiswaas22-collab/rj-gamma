"""Layer 1 SQLModel persistence for R30-F01 (Brand-Locked Slide Theme & Master Kit)."""

from __future__ import annotations

from sqlalchemy import Column, Index, String, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCoreF01State(SQLModel, table=True):
    """Normalized tenant-scoped state entity for R30-F01."""

    __tablename__ = "rj_gamma_core_f01_state_f01"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_r30_f01_tenant_idem"),
        Index("ix_r30_f01_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    idempotency_key: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    status: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    version: int = Field(default=1, nullable=False)
    payload_hash: str = Field(sa_column=Column(String(64), nullable=False))
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    audit_checksum: str = Field(sa_column=Column(String(64), nullable=False))
    degraded_fallback_used: bool = Field(default=False, nullable=False)
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
    updated_at: str = Field(sa_column=Column(String(64), nullable=False))


class RjGammaCoreF01Checkpoint(SQLModel, table=True):
    """Normalized tamper-evident checkpoint log purged on cascading delete."""

    __tablename__ = "rj_gamma_core_f01_checkpoint_f01"
    __table_args__ = (Index("ix_r30_f01_ckpt_tenant_res", "tenant_id", "resource_id"),)

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    resource_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    step_index: int = Field(nullable=False)
    status: str = Field(sa_column=Column(String(32), nullable=False))
    previous_checksum: str = Field(sa_column=Column(String(64), nullable=False))
    checksum: str = Field(sa_column=Column(String(64), nullable=False))
    timestamp: str = Field(sa_column=Column(String(64), nullable=False))
