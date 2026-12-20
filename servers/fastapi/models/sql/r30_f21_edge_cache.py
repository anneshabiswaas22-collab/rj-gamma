"""Layer 1 SQLModel entities for R30-F21 (Edge Caching, Streaming & Latency Optimization)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaEdgeCachePolicyF21(SQLModel, table=True):
    """Normalized tenant edge caching & latency SLA policy record for R30-F21."""

    __tablename__ = "rj_gamma_edge_cache_policies_f21"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f21_tenant_idem"),
        Index("ix_f21_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    origin_path: str = Field(max_length=512)
    ttl_seconds: int = Field(default=60)
    swr_seconds: int = Field(default=300)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaEdgeCacheMetricF21(SQLModel, table=True):
    """Immutable edge cache telemetry & purge metric record (preserved across DELETE)."""

    __tablename__ = "rj_gamma_edge_cache_metrics_f21"
    __table_args__ = (
        Index("ix_f21_metric_tenant_policy", "tenant_id", "policy_id"),
        Index("ix_f21_metric_tenant_surrogate", "tenant_id", "surrogate_key"),
    )

    id: str = Field(primary_key=True, max_length=64)
    policy_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    surrogate_key: str = Field(max_length=128)
    etag_sha256: str = Field(max_length=64)
    edge_latency_ms: float = Field(default=0.0)
    cache_status: str = Field(max_length=32)
    created_at: str = Field(max_length=40)
