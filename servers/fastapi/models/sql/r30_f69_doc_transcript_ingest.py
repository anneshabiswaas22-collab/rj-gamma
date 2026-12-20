"""SQLModel persistence tables for R30-F69 (PDF/DOCX/Meeting-Transcript-to-Deck Ingest)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class IngestPipelineF69(SQLModel, table=True):
    """Normalized tenant-scoped ingest pipeline metadata with ephemeral source hashing."""

    __tablename__ = "rj_gamma_ingest_pipelines_f69"
    __table_args__ = (
        Index("ix_f69_pipeline_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f69_pipeline_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    source_type: str = Field(default="pdf", max_length=32)
    source_filename: str = Field(max_length=255)
    source_sha256: str = Field(max_length=64)
    ephemeral_retention: bool = Field(default=True)
    slide_count: int = Field(default=0)
    citation_anchor_count: int = Field(default=0)
    status: str = Field(default="ingested", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class DistilledSlideNodeF69(SQLModel, table=True):
    """Ordered distilled slide node linked back to its source citation anchor."""

    __tablename__ = "rj_gamma_distilled_slide_nodes_f69"
    __table_args__ = (
        Index("ix_f69_node_tenant_pipeline", "tenant_id", "pipeline_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    pipeline_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    slide_order: int = Field(default=1)
    heading: str = Field(max_length=200)
    summary_text: str = Field(default="")
    source_citation_ref: str = Field(max_length=160)
    created_at: str = Field(max_length=40)
