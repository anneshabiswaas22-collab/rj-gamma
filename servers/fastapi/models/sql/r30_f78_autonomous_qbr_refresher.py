"""SQLModel persistence tables for R30-F78 (Autonomous QBR & Board-Deck Refresher)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class QbrRefreshRunF78(SQLModel, table=True):
    """Normalized tenant-scoped autonomous QBR & board-deck refresh run."""

    __tablename__ = "rj_gamma_qbr_refresh_runs_f78"
    __table_args__ = (
        Index("ix_f78_run_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f78_run_tenant_status", "tenant_id", "status"),
        Index("ix_f78_run_tenant_deck", "tenant_id", "deck_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    deck_id: str = Field(max_length=128)
    fiscal_quarter: str = Field(max_length=32)
    cron_schedule: str = Field(max_length=64)
    hitl_draft_only: bool = Field(default=True)
    anomaly_threshold_pct: float = Field(default=15.0)
    anomaly_count: int = Field(default=0)
    status: str = Field(default="draft_ready", max_length=32)
    report_sha256: str = Field(max_length=64)
    signature_hmac: str = Field(max_length=64)
    idempotency_key: str = Field(max_length=128)
    version: int = Field(default=1)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class QbrAnomalyFlagF78(SQLModel, table=True):
    """Normalized anomaly flag raised during a QBR refresh run."""

    __tablename__ = "rj_gamma_qbr_anomaly_flags_f78"
    __table_args__ = (
        Index("ix_f78_anomaly_tenant_run", "tenant_id", "run_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    run_id: str = Field(index=True, max_length=64)
    metric_name: str = Field(max_length=128)
    variance_pct: float = Field(default=0.0)
    severity: str = Field(max_length=16)
    cfo_highlighted: bool = Field(default=True)
    created_at: str = Field(max_length=40)
