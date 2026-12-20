"""SQLModel persistence tables for R30-F54 (Multilingual Slide Translation & RTL Mirror)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class SlideTranslationJobF54(SQLModel, table=True):
    """Normalized tenant-scoped multilingual slide translation and RTL mirror job."""

    __tablename__ = "rj_gamma_slide_translation_jobs_f54"
    __table_args__ = (
        Index("ix_f54_translation_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f54_translation_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    source_lang: str = Field(default="en", max_length=16)
    target_lang: str = Field(default="ar", max_length=16)
    slide_count: int = Field(default=30)
    rtl_mirrored: bool = Field(default=True)
    f45_reflow_applied: bool = Field(default=False)
    glossary_terms_locked: int = Field(default=0)
    text_expansion_pct: float = Field(default=0.0)
    translation_latency_sec: float = Field(default=0.0)
    status: str = Field(default="translated", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class GlossaryTermLockF54(SQLModel, table=True):
    """Tenant-scoped locked glossary term overrides applied during translation for R30-F54."""

    __tablename__ = "rj_gamma_glossary_term_locks_f54"
    __table_args__ = (
        Index("ix_f54_glossary_tenant_job", "tenant_id", "job_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    job_id: str = Field(max_length=64)
    source_term: str = Field(max_length=256)
    locked_target_term: str = Field(max_length=256)
    created_at: str = Field(max_length=40)
