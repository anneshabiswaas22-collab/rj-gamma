"""SQLModel persistence tables for R30-F58 (AI Cognitive-Load & Visual-Density Critic)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class CognitiveLoadAuditF58(SQLModel, table=True):
    """Normalized tenant-scoped cognitive-load and visual-density audit record."""

    __tablename__ = "rj_gamma_cognitive_load_audits_f58"
    __table_args__ = (
        Index("ix_f58_audit_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f58_audit_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    slide_count: int = Field(default=0)
    avg_word_count: float = Field(default=0.0)
    cognitive_load_score: float = Field(default=0.0)
    overloaded_slides_count: int = Field(default=0)
    recommended_layout_remix: str = Field(default="keep_current", max_length=64)
    status: str = Field(default="completed", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class SlideDensityFindingF58(SQLModel, table=True):
    """Per-slide word count and visual density finding linked to an F58 audit."""

    __tablename__ = "rj_gamma_slide_density_findings_f58"
    __table_args__ = (
        Index("ix_f58_finding_tenant_audit", "tenant_id", "audit_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    audit_id: str = Field(max_length=64)
    slide_index: int = Field(default=0)
    word_count: int = Field(default=0)
    density_grade: str = Field(default="optimal", max_length=32)
    remix_action: str = Field(default="keep_current", max_length=64)
    created_at: str = Field(max_length=40)
