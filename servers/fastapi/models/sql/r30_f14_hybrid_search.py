"""Layer 1 SQLModel entities for R30-F14 (R24 Hybrid Lexical-Vector Search Adapter)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaSearchSyncCheckpointF14(SQLModel, table=True):
    """Primary sync checkpoint record for R30-F14 hybrid lexical-vector search."""

    __tablename__ = "rj_gamma_search_sync_checkpoints_f14"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f14_tenant_idem"),
        Index("ix_f14_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="SYNCED", max_length=32)
    version: int = Field(default=1)
    index_name: str = Field(max_length=128)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaSearchDocF14(SQLModel, table=True):
    """Indexed document child record storing quantized 8-bit vector and search scores."""

    __tablename__ = "rj_gamma_search_docs_f14"
    __table_args__ = (
        UniqueConstraint("checkpoint_id", "doc_key", name="uq_f14_checkpoint_dockey"),
        Index("ix_f14_docs_tenant_cp", "tenant_id", "checkpoint_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    checkpoint_id: str = Field(
        foreign_key="rj_gamma_search_sync_checkpoints_f14.id",
        index=True,
        max_length=64,
    )
    tenant_id: str = Field(index=True, max_length=128)
    doc_key: str = Field(max_length=128)
    title: str = Field(max_length=256)
    body_text: str
    vector_json: str
    bm25_score: float = Field(default=0.0)
    rrf_score: float = Field(default=0.0)
    created_at: str = Field(max_length=40)
