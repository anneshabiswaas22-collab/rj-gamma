"""SQLModel persistence tables for R30-F45 (Constraint-Based Zero-Overflow Layout Engine)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class LayoutConstraintF45(SQLModel, table=True):
    """Normalized tenant-scoped slide layout constraint specification."""

    __tablename__ = "rj_gamma_layout_constraints_f45"
    __table_args__ = (
        Index("ix_f45_layout_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f45_layout_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    slide_id: str = Field(max_length=64)
    canvas_width_px: int = Field(default=1920)
    canvas_height_px: int = Field(default=1080)
    boxes_json: str = Field(default="[]")
    overflow_detected: bool = Field(default=False)
    auto_tighten_applied: bool = Field(default=False)
    auto_split_slides: int = Field(default=1)
    overflow_pct: float = Field(default=0.0)
    status: str = Field(default="solved", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class LayoutSolveRunF45(SQLModel, table=True):
    """Immutable audit ledger of Cassowary/Yoga flexbox layout solve passes."""

    __tablename__ = "rj_gamma_layout_solve_runs_f45"
    __table_args__ = (
        Index("ix_f45_solve_tenant_constraint", "tenant_id", "constraint_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    constraint_id: str = Field(max_length=64)
    solver_engine: str = Field(default="cassowary-yoga-flexbox", max_length=64)
    overflow_before_pct: float = Field(default=0.0)
    overflow_after_pct: float = Field(default=0.0)
    auto_split_count: int = Field(default=1)
    solve_duration_ms: float = Field(default=0.0)
    detail_json: str = Field(default="{}")
    created_at: str = Field(max_length=40)
