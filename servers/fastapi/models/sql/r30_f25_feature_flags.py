"""Layer 1 SQLModel entities for R30-F25 (R16 Feature Flags & Controlled Rollout SDK)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaFeatureFlagF25(SQLModel, table=True):
    """Normalized tenant-scoped feature flag & controlled rollout rule record."""

    __tablename__ = "rj_gamma_feature_flags_f25"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f25_tenant_idem"),
        Index("ix_f25_tenant_key", "tenant_id", "flag_key"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    flag_key: str = Field(max_length=128)
    rollout_percentage: int = Field(default=0)
    kill_switch: bool = Field(default=False)
    is_deleted: bool = Field(default=False)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaFlagEvaluationF25(SQLModel, table=True):
    """Immutable feature-flag evaluation audit ledger (preserved across DELETE)."""

    __tablename__ = "rj_gamma_flag_evaluations_f25"
    __table_args__ = (
        Index("ix_f25_eval_tenant_flag", "tenant_id", "flag_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    flag_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    subject_key: str = Field(max_length=128)
    bucket_value: int = Field(default=0)
    enabled: bool = Field(default=False)
    reason: str = Field(max_length=64)
    eval_ms: float = Field(default=0.0)
    created_at: str = Field(max_length=40)
