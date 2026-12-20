"""SQLModel persistence tables for R30-F65 (Multi-Format Reflow: 16:9 <-> Memo <-> Mobile)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class ReflowDocumentF65(SQLModel, table=True):
    """Normalized tenant-scoped single-source-of-truth semantic AST document for multi-format reflow."""

    __tablename__ = "rj_gamma_reflow_documents_f65"
    __table_args__ = (
        Index("ix_f65_reflow_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f65_reflow_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    title: str = Field(max_length=200)
    source_format: str = Field(default="16:9_deck", max_length=32)
    semantic_ast_json: str = Field(default="[]")
    target_formats_csv: str = Field(default="16:9_deck,a4_memo,mobile_vertical_9_16", max_length=128)
    block_count: int = Field(default=0)
    reading_time_sec: int = Field(default=60)
    status: str = Field(default="compiled", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class ReflowRenderTargetF65(SQLModel, table=True):
    """Compiled format target artifact (16:9 Deck, A4 Memo, Mobile 9:16) derived from the semantic AST."""

    __tablename__ = "rj_gamma_reflow_render_targets_f65"
    __table_args__ = (
        Index("ix_f65_target_tenant_doc", "tenant_id", "reflow_document_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    reflow_document_id: str = Field(max_length=64)
    target_format: str = Field(max_length=32)
    viewport_spec: str = Field(max_length=32)
    rendered_markup: str = Field(default="")
    output_sha256: str = Field(max_length=64)
    byte_size: int = Field(default=0)
    created_at: str = Field(max_length=40)
