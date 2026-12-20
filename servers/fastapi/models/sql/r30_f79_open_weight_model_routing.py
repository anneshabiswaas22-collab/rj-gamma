"""SQLModel persistence tables for R30-F79 (Open-Weight AI Model Research & Commercial-Safe Routing)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class OpenWeightRouteF79(SQLModel, table=True):
    """Normalized tenant-scoped commercial-safe open-weight model routing entry."""

    __tablename__ = "rj_gamma_open_weight_routes_f79"
    __table_args__ = (
        Index("ix_f79_route_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f79_route_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    route_name: str = Field(max_length=160)
    model_id: str = Field(max_length=160)
    license_spdx: str = Field(max_length=64)
    endpoint_url: str = Field(max_length=512)
    max_vram_gb: float = Field(default=24.0)
    cost_per_1m_tokens_usd: float = Field(default=0.0)
    commercial_safe: bool = Field(default=True)
    routing_score: float = Field(default=0.0)
    status: str = Field(default="active", max_length=32)
    policy_sha256: str = Field(max_length=64)
    signature_hmac: str = Field(max_length=64)
    idempotency_key: str = Field(max_length=128)
    version: int = Field(default=1)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class ModelLicenseAuditF79(SQLModel, table=True):
    """Immutable append-only SPDX commercial-safety audit entry for an open-weight route."""

    __tablename__ = "rj_gamma_model_license_audits_f79"
    __table_args__ = (
        Index("ix_f79_audit_tenant_route", "tenant_id", "route_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    route_id: str = Field(index=True, max_length=64)
    license_spdx: str = Field(max_length=64)
    decision: str = Field(max_length=32)
    audit_sha256: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
