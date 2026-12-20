"""SQLModel persistence tables for R30-F71 (Slide-Performance & Drop-Off Feedback Loop)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class SlideDropoffLoopF71(SQLModel, table=True):
    """Normalized tenant-scoped slide-performance and drop-off feedback loop."""

    __tablename__ = "rj_gamma_slide_dropoff_loops_f71"
    __table_args__ = (
        Index("ix_f71_loop_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f71_loop_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=128)
    dropoff_threshold_pct: float = Field(default=25.0)
    weak_slide_count: int = Field(default=0)
    avg_dwell_seconds: float = Field(default=0.0)
    status: str = Field(default="analyzed", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class SlideDwellMetricF71(SQLModel, table=True):
    """Per-slide dwell and drop-off metric linked to a feedback loop."""

    __tablename__ = "rj_gamma_slide_dwell_metrics_f71"
    __table_args__ = (
        Index("ix_f71_metric_tenant_loop", "tenant_id", "loop_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    loop_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    slide_index: int = Field(default=0)
    dwell_seconds: float = Field(default=0.0)
    dropoff_pct: float = Field(default=0.0)
    needs_rewrite: bool = Field(default=False)
    rewrite_recommendation: str = Field(default="", max_length=512)
    created_at: str = Field(max_length=40)
