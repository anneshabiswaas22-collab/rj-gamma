"""Layer 1 SQLModel persistence models for R30-F42 (Live R37 SQL BI & R07 Auto-Refresh Charts)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class LiveChartBindingF42(SQLModel, table=True):
    __tablename__ = "rj_gamma_live_chart_bindings_f42"
    __table_args__ = (
        Index("ix_r30_f42_tenant_idem", "tenant_id", "idempotency_key"),
        Index("ix_r30_f42_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    chart_title: str = Field(max_length=256)
    sql_query: str = Field(max_length=4096)
    chart_engine: str = Field(default="echarts", max_length=32)
    acl_policy_id: str = Field(default="r22:default-read", max_length=128)
    refresh_sla_ms: int = Field(default=3000)
    last_refresh_ms: float = Field(default=0.0)
    cached_snapshot_tag: str | None = Field(default=None, max_length=64)
    takeaway_callout: str = Field(default="", max_length=1024)
    status: str = Field(default="ACTIVE", index=True, max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(default="system", max_length=128)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class ChartRefreshSnapshotF42(SQLModel, table=True):
    __tablename__ = "rj_gamma_chart_refresh_snapshots_f42"
    __table_args__ = (Index("ix_r30_f42_snap_tenant_binding", "tenant_id", "binding_id"),)

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    binding_id: str = Field(index=True, max_length=128)
    chart_count: int = Field(default=20)
    duration_ms: float = Field(default=0.0)
    used_cached_fallback: bool = Field(default=False)
    snapshot_sha256: str = Field(max_length=64)
    created_at: str = Field(max_length=64)
