"""Layer 1 SQLModel persistence models for R30-F40 (Final Platform Integration — P5 Atelier Creative Studio)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaPlatformIntegrationF40(SQLModel, table=True):
    __tablename__ = "rj_gamma_platform_integration_f40"
    __table_args__ = (
        Index("ix_r30_f40_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f40_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="CONNECTED", index=True, max_length=32)
    version: int = Field(default=1)
    platform_id: str = Field(default="P5", max_length=16)
    sdk_version: str = Field(default="contracts.platform.sdk.p1_p8.v1", max_length=64)
    standalone_verified: bool = Field(default=True)
    participants_json: str = Field(default="[]")
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaPlatformHandoffEventF40(SQLModel, table=True):
    __tablename__ = "rj_gamma_platform_handoff_events_f40"
    __table_args__ = (Index("ix_r30_f40_hnd_tenant_int", "tenant_id", "integration_id"),)

    id: str = Field(primary_key=True, max_length=128)
    integration_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    source_repo: str = Field(max_length=16)
    target_repo: str = Field(max_length=16)
    event_topic: str = Field(max_length=128)
    standalone_ok: bool = Field(default=True)
    created_at: str = Field(max_length=64)
