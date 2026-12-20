"""Layer 1 SQLModel persistence models for R30-F32 (Sandboxed Plugin & Marketplace Hook Runtime)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaInstalledExtensionsF32(SQLModel, table=True):
    __tablename__ = "rj_gamma_installed_extensions_f32"
    __table_args__ = (
        Index("ix_r30_f32_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f32_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="ACTIVE", index=True, max_length=32)
    version: int = Field(default=1)
    plugin_slug: str = Field(index=True, max_length=128)
    plugin_version: str = Field(max_length=64)
    hook_event: str = Field(max_length=128)
    capabilities_json: str = Field(default="[]")
    manifest_sha256: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaPluginExecutionLogF32(SQLModel, table=True):
    __tablename__ = "rj_gamma_plugin_execution_log_f32"
    __table_args__ = (Index("ix_r30_f32_exec_tenant_ext", "tenant_id", "extension_id"),)

    id: str = Field(primary_key=True, max_length=128)
    extension_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    hook_event: str = Field(max_length=128)
    allowed: bool = Field(default=True)
    cold_start_ms: float = Field(default=0.0)
    payload_sha256: str = Field(max_length=64)
    created_at: str = Field(max_length=64)
