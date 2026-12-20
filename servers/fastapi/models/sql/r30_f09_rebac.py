"""Layer 1 SQLModel persistence for R30-F09 (R22 Authzed ReBAC & Tenant Isolation)."""

from __future__ import annotations

from sqlalchemy import Column, Index, String, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaReliabilityIncidentF09(SQLModel, table=True):
    """Normalized tenant-scoped ReBAC isolation policy state for R30-F09."""

    __tablename__ = "rj_gamma_reliability_incidents_f09"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_r30_f09_tenant_idem"),
        Index("ix_r30_f09_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    idempotency_key: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    request_hash: str = Field(sa_column=Column(String(64), nullable=False))
    status: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    version: int = Field(default=1, nullable=False)
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    audit_checksum: str = Field(sa_column=Column(String(64), nullable=False))
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
    updated_at: str = Field(sa_column=Column(String(64), nullable=False))


class RjGammaRebacTupleF09(SQLModel, table=True):
    """Normalized tenant-scoped ReBAC relationship tuple store for R30-F09."""

    __tablename__ = "rj_gamma_rebac_tuples_f09"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "policy_id",
            "object_type",
            "object_id",
            "relation",
            "subject_id",
            name="uq_r30_f09_tuple_unique",
        ),
        Index("ix_r30_f09_tuples_tenant_policy", "tenant_id", "policy_id"),
        Index(
            "ix_r30_f09_tuples_lookup",
            "tenant_id",
            "policy_id",
            "object_type",
            "object_id",
            "relation",
        ),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    policy_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    object_type: str = Field(sa_column=Column(String(64), nullable=False))
    object_id: str = Field(sa_column=Column(String(128), nullable=False))
    relation: str = Field(sa_column=Column(String(64), nullable=False))
    subject_id: str = Field(sa_column=Column(String(128), nullable=False))
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
