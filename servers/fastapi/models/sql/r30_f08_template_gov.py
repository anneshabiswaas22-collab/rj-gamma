"""Layer 1 SQLModel persistence for R30-F08 (Enterprise Template Governance R22)."""

from __future__ import annotations

from sqlalchemy import (
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlmodel import Field, SQLModel


class RjGammaCoreF08State(SQLModel, table=True):
    """Normalized tenant-scoped governance state entity for R30-F08."""

    __tablename__ = "rj_gamma_core_f08_state_f08"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_r30_f08_tenant_idem"),
        Index("ix_r30_f08_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    idempotency_key: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    request_hash: str = Field(sa_column=Column(String(64), nullable=False))
    status: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    version: int = Field(default=1, sa_column=Column(Integer, nullable=False, default=1))
    abi_version: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    audit_checksum: str = Field(sa_column=Column(String(64), nullable=False))
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
    updated_at: str = Field(sa_column=Column(String(64), nullable=False))


class RjGammaCoreF08Policy(SQLModel, table=True):
    """Normalized child capability & resource-quota policy rows for R30-F08."""

    __tablename__ = "rj_gamma_core_f08_policies"
    __table_args__ = (
        Index("ix_r30_f08_policies_tenant_tpl", "tenant_id", "template_id"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    template_id: str = Field(
        sa_column=Column(
            String(128),
            ForeignKey("rj_gamma_core_f08_state_f08.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    capability_scope: str = Field(sa_column=Column(String(128), nullable=False))
    max_cpu_ms: int = Field(sa_column=Column(Integer, nullable=False))
    max_memory_mb: int = Field(sa_column=Column(Integer, nullable=False))
    policy_hash: str = Field(sa_column=Column(String(64), nullable=False))
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
