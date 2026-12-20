"""SQLModel persistence tables for R30-F66 (WCAG 2.2 AA Slide Accessibility Auditor)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class WcagAuditF66(SQLModel, table=True):
    """Normalized tenant-scoped WCAG 2.2 AA slide accessibility audit record."""

    __tablename__ = "rj_gamma_wcag_audits_f66"
    __table_args__ = (
        Index("ix_f66_audit_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f66_audit_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    slide_index: int = Field(default=0)
    fg_hex: str = Field(max_length=7)
    bg_hex: str = Field(max_length=7)
    contrast_ratio: float = Field(default=21.0)
    wcag_aa_passed: bool = Field(default=True)
    missing_alt_count: int = Field(default=0)
    reading_order_valid: bool = Field(default=True)
    pdf_ua2_ready: bool = Field(default=True)
    status: str = Field(default="audited", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class WcagFindingF66(SQLModel, table=True):
    """Child finding row for a WCAG 2.2 AA slide accessibility audit."""

    __tablename__ = "rj_gamma_wcag_findings_f66"
    __table_args__ = (
        Index("ix_f66_finding_tenant_audit", "tenant_id", "audit_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    audit_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    criterion: str = Field(max_length=32)
    severity: str = Field(max_length=16)
    auto_fix_suggestion: str = Field(default="")
    created_at: str = Field(max_length=40)
