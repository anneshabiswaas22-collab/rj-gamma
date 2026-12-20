"""Layer 1 SQLModel entities for R30-F19 (Zero-Friction Importer & Interactive Templates)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaOnboardingProgressF19(SQLModel, table=True):
    """Primary onboarding & import progress record for R30-F19."""

    __tablename__ = "rj_gamma_onboarding_progress_f19"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f19_tenant_idem"),
        Index("ix_f19_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    current_stage: str = Field(default="UPLOAD", max_length=32)
    source_format: str = Field(max_length=32)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaImportedTemplateF19(SQLModel, table=True):
    """Imported interactive slide template child record for R30-F19."""

    __tablename__ = "rj_gamma_imported_templates_f19"
    __table_args__ = (
        UniqueConstraint("progress_id", "template_slug", name="uq_f19_progress_slug"),
        Index("ix_f19_templates_tenant_progress", "tenant_id", "progress_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    progress_id: str = Field(
        foreign_key="rj_gamma_onboarding_progress_f19.id",
        index=True,
        max_length=64,
    )
    tenant_id: str = Field(index=True, max_length=128)
    template_slug: str = Field(max_length=128)
    slide_count: int = Field(default=0)
    quality_score: float = Field(default=0.0)
    structure_json: str
    created_at: str = Field(max_length=40)
