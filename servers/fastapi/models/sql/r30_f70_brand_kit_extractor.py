"""SQLModel persistence tables for R30-F70 (Brand-Kit Auto-Extractor: URL/PDF/Figma)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class BrandKitExtractionF70(SQLModel, table=True):
    """Normalized tenant-scoped brand-kit auto-extraction job from URL, PDF, or Figma."""

    __tablename__ = "rj_gamma_brand_kit_extractions_f70"
    __table_args__ = (
        Index("ix_f70_brand_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f70_brand_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    brand_name: str = Field(max_length=160)
    source_kind: str = Field(default="url", max_length=32)
    source_locator: str = Field(max_length=512)
    primary_font_family: str = Field(default="Inter", max_length=128)
    secondary_font_family: str = Field(default="Source Serif 4", max_length=128)
    dtcg_bundle_json: str = Field(default="{}")
    token_count: int = Field(default=0)
    status: str = Field(default="extracted", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class DtcgDesignTokenF70(SQLModel, table=True):
    """Individual W3C DTCG design token extracted for a brand kit."""

    __tablename__ = "rj_gamma_dtcg_design_tokens_f70"
    __table_args__ = (
        Index("ix_f70_token_tenant_extraction", "tenant_id", "extraction_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    extraction_id: str = Field(max_length=64)
    token_path: str = Field(max_length=128)
    token_type: str = Field(max_length=32)
    token_value: str = Field(max_length=256)
    created_at: str = Field(max_length=40)
