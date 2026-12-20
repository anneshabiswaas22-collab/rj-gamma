"""SQLModel persistence tables for R30-F61 (Sovereign Air-Gapped Self-Hosted Deck Stack)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class SovereignDeploymentF61(SQLModel, table=True):
    """Normalized tenant-scoped sovereign air-gapped deck stack deployment."""

    __tablename__ = "rj_gamma_sovereign_deployments_f61"
    __table_args__ = (
        Index("ix_f61_deploy_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f61_deploy_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    deployment_name: str = Field(max_length=128)
    runtime_engine: str = Field(default="ollama", max_length=32)
    model_digest_sha256: str = Field(max_length=64)
    storage_backend: str = Field(default="minio", max_length=32)
    airgap_egress_policy: str = Field(default="zero_egress", max_length=32)
    helm_chart_version: str = Field(default="1.0.0", max_length=32)
    dependency_graph_json: str = Field(default="{}")
    manifest_yaml: str = Field(default="")
    attestation_hmac: str = Field(max_length=64)
    status: str = Field(default="active", max_length=32)
    version: int = Field(default=1)
    idempotency_key: str = Field(max_length=128)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class AirgapEgressAuditF61(SQLModel, table=True):
    """Child egress compliance audit records emitted for R30-F61 sovereign deployments."""

    __tablename__ = "rj_gamma_airgap_egress_audits_f61"
    __table_args__ = (
        Index("ix_f61_audit_tenant_deploy", "tenant_id", "deployment_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    deployment_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    probe_target: str = Field(max_length=256)
    blocked_egress_count: int = Field(default=0)
    compliance_status: str = Field(default="compliant", max_length=32)
    evidence_sha256: str = Field(max_length=64)
    audited_at: str = Field(max_length=40)
