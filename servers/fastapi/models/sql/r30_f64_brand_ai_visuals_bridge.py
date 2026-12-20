"""SQLModel persistence tables for R30-F64 (Brand-Consistent AI Visuals Bridge R17)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class BrandVisualJobF64(SQLModel, table=True):
    """Normalized tenant-scoped brand-consistent AI visual generation job."""

    __tablename__ = "rj_gamma_brand_visual_jobs_f64"
    __table_args__ = (
        Index("ix_f64_visual_job_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f64_visual_job_tenant_status", "tenant_id", "status"),
        Index("ix_f64_visual_job_tenant_deck", "tenant_id", "deck_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    deck_id: str = Field(max_length=64)
    slide_index: int = Field(default=1)
    brand_kit_id: str = Field(max_length=64)
    palette_hex_json: str = Field(default="[]")
    style_lora_ref: str = Field(default="", max_length=256)
    art_director_prompt: str = Field(default="")
    aspect_ratio: str = Field(default="16:9", max_length=16)
    dependency_graph_json: str = Field(default='{"nodes":[],"edges":[]}')
    provenance_hmac: str = Field(max_length=64)
    status: str = Field(default="synthesized", max_length=32)
    version: int = Field(default=1)
    idempotency_key: str = Field(max_length=128)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class C2paVisualAssetF64(SQLModel, table=True):
    """Child table storing C2PA-signed visual assets synthesized for R30-F64 jobs."""

    __tablename__ = "rj_gamma_c2pa_visual_assets_f64"
    __table_args__ = (
        Index("ix_f64_asset_tenant_job", "tenant_id", "visual_job_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    visual_job_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    asset_format: str = Field(default="svg", max_length=16)
    c2pa_manifest_sha256: str = Field(max_length=64)
    palette_compliance_score: float = Field(default=1.0)
    preview_svg: str = Field(default="")
    created_at: str = Field(max_length=40)
