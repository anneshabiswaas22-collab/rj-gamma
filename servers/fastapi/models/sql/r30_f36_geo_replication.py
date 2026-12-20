"""Layer 1 SQLModel persistence models for R30-F36 (Active-Active Multi-Region Geo-Replication)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaRegionalShardDirectoryF36(SQLModel, table=True):
    __tablename__ = "rj_gamma_regional_shard_directory_f36"
    __table_args__ = (
        Index("ix_r30_f36_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f36_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="ACTIVE", index=True, max_length=32)
    version: int = Field(default=1)
    home_region: str = Field(index=True, max_length=32)
    replica_regions_json: str = Field(default="[]")
    routing_mode: str = Field(default="active_active", max_length=32)
    ttfb_ms: float = Field(default=0.0)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaReplicationLagEventF36(SQLModel, table=True):
    __tablename__ = "rj_gamma_replication_lag_events_f36"
    __table_args__ = (Index("ix_r30_f36_lag_tenant_shard", "tenant_id", "shard_id"),)

    id: str = Field(primary_key=True, max_length=128)
    shard_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    target_region: str = Field(max_length=32)
    lag_ms: float = Field(default=0.0)
    healthy: bool = Field(default=True)
    created_at: str = Field(max_length=64)
