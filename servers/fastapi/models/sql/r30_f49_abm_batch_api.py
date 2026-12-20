"""SQLModel persistence tables for R30-F49 (Programmatic 1,000-Deck/Min ABM Batch API)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class AbmBatchJobF49(SQLModel, table=True):
    """Normalized tenant-scoped ABM batch deck generation job."""

    __tablename__ = "rj_gamma_abm_batch_jobs_f49"
    __table_args__ = (
        Index("ix_f49_job_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f49_job_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    campaign_name: str = Field(max_length=128)
    template_id: str = Field(max_length=64)
    pages_per_deck: int = Field(default=12)
    deck_count: int = Field(default=1)
    cached_slots_used: bool = Field(default=True)
    estimated_duration_sec: float = Field(default=0.0)
    throughput_decks_per_min: float = Field(default=0.0)
    status: str = Field(default="queued", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class AbmDeckItemF49(SQLModel, table=True):
    """Tenant-isolated per-prospect deck item belonging to an ABM batch job."""

    __tablename__ = "rj_gamma_abm_deck_items_f49"
    __table_args__ = (
        Index("ix_f49_deck_tenant_job", "tenant_id", "job_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    job_id: str = Field(max_length=64)
    prospect_domain: str = Field(max_length=255)
    variables_json: str = Field(default="{}")
    render_status: str = Field(default="queued", max_length=32)
    created_at: str = Field(max_length=40)
