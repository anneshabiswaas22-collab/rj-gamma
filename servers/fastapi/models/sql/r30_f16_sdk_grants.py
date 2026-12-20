"""Layer 1 SQLModel entities for R30-F16 (Frozen v1.0 OpenAPI/gRPC & Typed Client SDKs)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaApiKeyGrantF16(SQLModel, table=True):
    """Normalized scoped API key grant and frozen v1.0 schema lock record."""

    __tablename__ = "rj_gamma_api_key_grants_f16"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f16_tenant_idem"),
        Index("ix_f16_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    sdk_language: str = Field(max_length=32)
    contract_version: str = Field(default="v1.0", max_length=32)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaSdkArtifactF16(SQLModel, table=True):
    """Immutable generated typed client SDK artifact ledger."""

    __tablename__ = "rj_gamma_sdk_artifacts_f16"
    __table_args__ = (
        Index("ix_f16_artifacts_tenant_grant", "tenant_id", "grant_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    grant_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    language: str = Field(max_length=32)
    package_name: str = Field(max_length=128)
    schema_sha256: str = Field(max_length=64)
    codegen_manifest_json: str
    created_at: str = Field(max_length=40)
