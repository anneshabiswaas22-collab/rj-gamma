"""SQLModel persistence tables for R30-F51 (R35 Papermark 1-Click VDR & NDA Publish)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class VdrPublishJobF51(SQLModel, table=True):
    """Normalized tenant-scoped R35 Papermark VDR & NDA publish job."""

    __tablename__ = "rj_gamma_vdr_publish_jobs_f51"
    __table_args__ = (
        Index("ix_f51_vdr_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f51_vdr_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    vdr_room_name: str = Field(max_length=128)
    recipient_email: str = Field(max_length=254)
    nda_required: bool = Field(default=True)
    dynamic_watermark_enabled: bool = Field(default=True)
    r35_online: bool = Field(default=True)
    fallback_r01_pdf: bool = Field(default=False)
    publish_latency_ms: float = Field(default=0.0)
    vdr_share_url: str = Field(max_length=512)
    status: str = Field(default="published", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class VdrAccessLogF51(SQLModel, table=True):
    """Immutable viewer access & NDA acceptance ledger for R30-F51."""

    __tablename__ = "rj_gamma_vdr_access_logs_f51"
    __table_args__ = (
        Index("ix_f51_access_tenant_job", "tenant_id", "job_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    job_id: str = Field(max_length=64)
    viewer_email: str = Field(max_length=254)
    nda_accepted: bool = Field(default=False)
    watermark_tag: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
