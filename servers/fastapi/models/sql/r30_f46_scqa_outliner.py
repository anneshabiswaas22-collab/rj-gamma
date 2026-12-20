"""SQLModel persistence tables for R30-F46 (Executive Narrative & SCQA Pyramid Outliner)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class ScqaOutlineF46(SQLModel, table=True):
    """Normalized tenant-scoped SCQA/Minto pyramid executive narrative outline."""

    __tablename__ = "rj_gamma_scqa_outlines_f46"
    __table_args__ = (
        Index("ix_f46_scqa_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f46_scqa_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_title: str = Field(max_length=256)
    deck_mode: str = Field(default="scqa_minto", max_length=32)
    situation: str = Field(default="")
    complication: str = Field(default="")
    question: str = Field(default="")
    answer: str = Field(default="")
    action_titles_json: str = Field(default="[]")
    acceptance_score_pct: float = Field(default=0.0)
    status: str = Field(default="draft", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class ScqaOutlineNodeF46(SQLModel, table=True):
    """Individual node inside an SCQA/Minto pyramid outline DAG."""

    __tablename__ = "rj_gamma_scqa_outline_nodes_f46"
    __table_args__ = (
        Index("ix_f46_nodes_tenant_outline", "tenant_id", "outline_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    outline_id: str = Field(max_length=64)
    node_key: str = Field(max_length=64)
    parent_key: str | None = Field(default=None, max_length=64)
    action_title: str = Field(max_length=512)
    pillar: str = Field(default="answer", max_length=32)
    created_at: str = Field(max_length=40)
