"""Layer 1 SQLModel persistence models for R30-F31 (Air-Gapped Sovereign Docker/Helm Bundle)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaDeploymentReleaseMetaF31(SQLModel, table=True):
    __tablename__ = "rj_gamma_deployment_release_meta_f31"
    __table_args__ = (
        Index("ix_r30_f31_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f31_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="SYNCED", index=True, max_length=32)
    version: int = Field(default=1)
    release_tag: str = Field(max_length=128)
    chart_version: str = Field(max_length=64)
    airgapped_mode: bool = Field(default=True)
    image_digest_sha256: str = Field(max_length=64)
    helm_values_yaml: str = Field(default="")
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaDeploymentDriftEventF31(SQLModel, table=True):
    __tablename__ = "rj_gamma_deployment_drift_events_f31"
    __table_args__ = (Index("ix_r30_f31_drift_tenant_release", "tenant_id", "release_id"),)

    id: str = Field(primary_key=True, max_length=128)
    release_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    component: str = Field(max_length=64)
    expected_digest: str = Field(max_length=64)
    observed_digest: str = Field(max_length=64)
    reconciled: bool = Field(default=False)
    created_at: str = Field(max_length=64)
