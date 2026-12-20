"""SQLModel persistence tables for R30-F75 (Headless Generation Queue & Cost Ledger)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class HeadlessQueueJobF75(SQLModel, table=True):
    """Normalized tenant-scoped headless deck generation queue job."""

    __tablename__ = "rj_gamma_headless_jobs_f75"
    __table_args__ = (
        Index("ix_f75_job_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f75_job_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    batch_name: str = Field(max_length=160)
    deck_count: int = Field(default=1)
    model_tier: str = Field(default="balanced", max_length=32)
    tenant_budget_cap_usd: float = Field(default=50.0)
    estimated_cost_usd: float = Field(default=0.0)
    queue_name: str = Field(default="decks-default", max_length=64)
    status: str = Field(default="queued", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class DeckCostLedgerEntryF75(SQLModel, table=True):
    """Immutable append-only per-job LLM cost ledger entry."""

    __tablename__ = "rj_gamma_deck_cost_ledger_f75"
    __table_args__ = (
        Index("ix_f75_ledger_tenant_job", "tenant_id", "job_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    job_id: str = Field(max_length=64)
    model_tier: str = Field(max_length=32)
    deck_count: int = Field(default=1)
    unit_cost_usd: float = Field(default=0.0)
    total_cost_usd: float = Field(default=0.0)
    ledger_hmac: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
