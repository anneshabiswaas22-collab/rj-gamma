"""Layer 1 SQLModel persistence for R30-F06 (R02 Narrated Async Video Pitch Export)."""

from __future__ import annotations

from sqlalchemy import Column, Float, Index, Integer, String, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCoreF06State(SQLModel, table=True):
    """Normalized tenant-scoped state entity for R30-F06 video pitch exports."""

    __tablename__ = "rj_gamma_core_f06_state_f06"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_r30_f06_tenant_idem"),
        Index("ix_r30_f06_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f06_tenant_created", "tenant_id", "created_at"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    idempotency_key: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    request_hash: str = Field(sa_column=Column(String(64), nullable=False))
    status: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    version: int = Field(default=1, sa_column=Column(Integer, nullable=False))
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    audit_checksum: str = Field(sa_column=Column(String(64), nullable=False))
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
    updated_at: str = Field(sa_column=Column(String(64), nullable=False))


class RjGammaCoreF06Segment(SQLModel, table=True):
    """Normalized child narrated segment rows purged on cascading delete."""

    __tablename__ = "rj_gamma_core_f06_segments"
    __table_args__ = (
        Index("ix_r30_f06_seg_tenant_export", "tenant_id", "export_id"),
        Index("ix_r30_f06_seg_tenant_export_idx", "tenant_id", "export_id", "segment_index"),
    )

    id: str = Field(sa_column=Column(String(128), primary_key=True))
    export_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    tenant_id: str = Field(sa_column=Column(String(128), nullable=False, index=True))
    segment_index: int = Field(sa_column=Column(Integer, nullable=False))
    title: str = Field(sa_column=Column(String(160), nullable=False))
    script_text: str = Field(sa_column=Column(Text, nullable=False))
    duration_ms: int = Field(sa_column=Column(Integer, nullable=False))
    tags_json: str = Field(sa_column=Column(Text, nullable=False))
    rrf_score: float = Field(sa_column=Column(Float, nullable=False))
    checksum: str = Field(sa_column=Column(String(64), nullable=False))
    created_at: str = Field(sa_column=Column(String(64), nullable=False))
