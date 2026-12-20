"""Layer 1 SQLModel persistence models for R30-F30 (R34 Neural OCR & R43 Attachment Ingestion)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaOcrExtractionJobF30(SQLModel, table=True):
    __tablename__ = "rj_gamma_ocr_extraction_jobs_f30"
    __table_args__ = (
        Index("ix_r30_f30_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f30_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="COMPLETED", index=True, max_length=32)
    version: int = Field(default=1)
    filename: str = Field(max_length=256)
    mime_type: str = Field(max_length=128)
    ocr_engine: str = Field(max_length=64)
    page_count: int = Field(default=1)
    avg_confidence: float = Field(default=0.95)
    doc_sha256: str = Field(max_length=64)
    markdown_output: str = Field(default="")
    payload_json: str = Field(default="{}")
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaOcrBlockF30(SQLModel, table=True):
    __tablename__ = "rj_gamma_ocr_blocks_f30"
    __table_args__ = (Index("ix_r30_f30_blk_tenant_job", "tenant_id", "job_id"),)

    id: str = Field(primary_key=True, max_length=128)
    job_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    page_number: int = Field(default=1)
    block_type: str = Field(max_length=32)
    text_content: str = Field(default="")
    bbox_json: str = Field(default="[0,0,100,20]")
    confidence: float = Field(default=0.95)
    created_at: str = Field(max_length=64)
