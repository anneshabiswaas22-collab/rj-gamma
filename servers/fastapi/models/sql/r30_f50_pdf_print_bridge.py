"""SQLModel persistence tables for R30-F50 (R01 Gotenberg PDF/UA-2 & CMYK Print Bridge)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class PdfPrintJobF50(SQLModel, table=True):
    """Normalized tenant-scoped PDF/UA-2 & CMYK print bridge job."""

    __tablename__ = "rj_gamma_pdf_print_jobs_f50"
    __table_args__ = (
        Index("ix_f50_pdf_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f50_pdf_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    slide_count: int = Field(default=20)
    color_profile: str = Field(default="CMYK-FOGRA39", max_length=32)
    pdf_standard: str = Field(default="PDF/UA-2", max_length=32)
    zero_disk_streaming: bool = Field(default=True)
    r01_grpc_endpoint: str = Field(default="r01-own-01.internal:50051", max_length=128)
    local_browser_fallback: bool = Field(default=False)
    render_latency_ms: float = Field(default=0.0)
    pdf_sha256: str = Field(max_length=64)
    status: str = Field(default="rendered", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class PdfUa2AuditF50(SQLModel, table=True):
    """Immutable accessibility & print preflight audit ledger for R30-F50."""

    __tablename__ = "rj_gamma_pdf_ua2_audit_f50"
    __table_args__ = (
        Index("ix_f50_audit_tenant_job", "tenant_id", "job_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    job_id: str = Field(max_length=64)
    tagged_structure_valid: bool = Field(default=True)
    cmyk_profile_embedded: bool = Field(default=True)
    ada_wcag_aa_passed: bool = Field(default=True)
    sla_under_400ms: bool = Field(default=True)
    detail_json: str = Field(default="{}")
    created_at: str = Field(max_length=40)
