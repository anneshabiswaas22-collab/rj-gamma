"""Layer 1 SQLModel entities for R30-F24 (R01 Deterministic PDF & Branded Report Export)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaPdfExportJobF24(SQLModel, table=True):
    """Normalized tenant PDF export job record for R30-F24."""

    __tablename__ = "rj_gamma_pdf_export_jobs_f24"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f24_tenant_idem"),
        Index("ix_f24_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="QUEUED", max_length=32)
    version: int = Field(default=1)
    report_title: str = Field(max_length=256)
    pdf_standard: str = Field(default="PDF/A-2b", max_length=32)
    page_count: int = Field(default=1)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaPdfExportArtifactF24(SQLModel, table=True):
    """Content-addressable deterministic PDF artifact record for R30-F24."""

    __tablename__ = "rj_gamma_pdf_export_artifacts_f24"
    __table_args__ = (
        UniqueConstraint("tenant_id", "job_id", "content_sha256", name="uq_f24_artifact_digest"),
        Index("ix_f24_artifact_tenant_job", "tenant_id", "job_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    job_id: str = Field(
        foreign_key="rj_gamma_pdf_export_jobs_f24.id",
        max_length=64,
        index=True,
    )
    tenant_id: str = Field(index=True, max_length=128)
    artifact_uri: str = Field(max_length=512)
    content_sha256: str = Field(max_length=64)
    size_bytes: int = Field(default=0)
    brand_theme_id: str = Field(default="default", max_length=128)
    created_at: str = Field(max_length=40)
