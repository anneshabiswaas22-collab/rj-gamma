"""SQLModel persistence tables for R30-F56 (Slide-Level Branching & Visual Diff History)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class SlideBranchF56(SQLModel, table=True):
    """Normalized tenant-scoped Git-like slide branch with immutable AST snapshot hashes."""

    __tablename__ = "rj_gamma_slide_branches_f56"
    __table_args__ = (
        Index("ix_f56_branch_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f56_branch_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    branch_name: str = Field(max_length=128)
    base_snapshot_hash: str = Field(max_length=64)
    head_snapshot_hash: str = Field(max_length=64)
    changed_slides_count: int = Field(default=0)
    diff_summary_json: str = Field(default="{}")
    status: str = Field(default="open", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class SlideDiffEntryF56(SQLModel, table=True):
    """Per-slide visual diff entry (added/modified/deleted) belonging to a slide branch."""

    __tablename__ = "rj_gamma_slide_diff_entries_f56"
    __table_args__ = (
        Index("ix_f56_diff_tenant_branch", "tenant_id", "branch_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    branch_id: str = Field(max_length=64)
    slide_index: int = Field(default=0)
    change_type: str = Field(default="modified", max_length=16)
    ast_patch_json: str = Field(default="{}")
    created_at: str = Field(max_length=40)
