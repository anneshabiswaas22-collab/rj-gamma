"""Layer 1 SQLModel persistence models for R30-F44 (Multi-Player CRDT Slide Canvas & Pins)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class CrdtSlideDocF44(SQLModel, table=True):
    __tablename__ = "rj_gamma_crdt_slide_docs_f44"
    __table_args__ = (
        Index("ix_r30_f44_tenant_idem", "tenant_id", "idempotency_key"),
        Index("ix_r30_f44_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    deck_id: str = Field(index=True, max_length=128)
    slide_id: str = Field(index=True, max_length=128)
    vector_clock_json: str = Field(default="{}")
    crdt_state_json: str = Field(default="{}")
    sync_p95_ms: float = Field(default=0.0)
    slide_acl_scope: str = Field(default="tenant:editor", max_length=128)
    per_slide_split: bool = Field(default=False)
    status: str = Field(default="ACTIVE", index=True, max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class CrdtCanvasPinF44(SQLModel, table=True):
    __tablename__ = "rj_gamma_crdt_canvas_pins_f44"
    __table_args__ = (Index("ix_r30_f44_pin_tenant_doc", "tenant_id", "doc_id"),)

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    doc_id: str = Field(index=True, max_length=128)
    x_pos: float = Field(default=0.0)
    y_pos: float = Field(default=0.0)
    comment_text: str = Field(default="", max_length=2000)
    resolved: bool = Field(default=False)
    author_id: str = Field(max_length=128)
    created_at: str = Field(max_length=64)
