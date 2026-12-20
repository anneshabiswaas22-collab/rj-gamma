"""Layer 1 SQLModel entities for R30-F28 (R42 LightRAG Multi-Hop Context Enrichment)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaGraphSyncEntitiesF28(SQLModel, table=True):
    """Normalized LightRAG knowledge-graph sync record for R30-F28."""

    __tablename__ = "rj_gamma_graph_sync_entities_f28"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f28_tenant_idem"),
        Index("ix_f28_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    graph_name: str = Field(max_length=200)
    entities_json: str = Field(default="[]")
    entity_count: int = Field(default=0)
    edge_count: int = Field(default=0)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaGraphEdgesF28(SQLModel, table=True):
    """Directed edge record belonging to a LightRAG multi-hop graph."""

    __tablename__ = "rj_gamma_graph_edges_f28"
    __table_args__ = (
        Index("ix_f28_edge_tenant_graph", "tenant_id", "graph_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    graph_id: str = Field(index=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    source_entity: str = Field(max_length=128)
    target_entity: str = Field(max_length=128)
    relation_type: str = Field(default="related_to", max_length=64)
    weight: float = Field(default=1.0)
    created_at: str = Field(max_length=40)
