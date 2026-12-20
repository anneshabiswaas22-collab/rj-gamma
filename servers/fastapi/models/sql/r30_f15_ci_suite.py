"""Layer 1 SQLModel entities for R30-F15 (Automated Contract, Load & Regression CI Suite)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCiQualitySnapshotF15(SQLModel, table=True):
    """Normalized CI quality snapshot record for R30-F15."""

    __tablename__ = "rj_gamma_ci_quality_snapshots_f15"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f15_tenant_idem"),
        Index("ix_f15_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="PASSED", max_length=32)
    version: int = Field(default=1)
    suite_name: str = Field(max_length=128)
    breaking_drift_count: int = Field(default=0)
    idor_violations_count: int = Field(default=0)
    pipeline_runtime_seconds: float = Field(default=0.0)
    is_deleted: bool = Field(default=False)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaCiDriftFindingF15(SQLModel, table=True):
    """Immutable CI contract drift & IDOR audit finding ledger."""

    __tablename__ = "rj_gamma_ci_drift_findings_f15"
    __table_args__ = (
        Index("ix_f15_findings_tenant_snap", "tenant_id", "snapshot_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    snapshot_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    finding_type: str = Field(max_length=64)
    severity: str = Field(max_length=32)
    path_key: str = Field(max_length=256)
    detail: str
    created_at: str = Field(max_length=40)
