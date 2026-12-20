"""SQLModel persistence tables for R30-F74 (1-Click Co-Brand & Dark/Light Restyler)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class CobrandRestyleF74(SQLModel, table=True):
    """Normalized tenant-scoped co-brand and dark/light theme restyle job."""

    __tablename__ = "rj_gamma_cobrand_restyles_f74"
    __table_args__ = (
        Index("ix_f74_restyle_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f74_restyle_tenant_deck", "tenant_id", "deck_id"),
        Index("ix_f74_restyle_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=128)
    prospect_name: str = Field(max_length=160)
    theme_mode: str = Field(default="light", max_length=16)
    prospect_accent_hex: str = Field(max_length=7)
    prospect_logo_url: str | None = Field(default=None, max_length=512)
    master_lock_respected: bool = Field(default=True)
    swap_count: int = Field(default=0)
    status: str = Field(default="applied", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class SemanticTokenSwapF74(SQLModel, table=True):
    """Individual semantic token swap generated for a co-brand restyle job."""

    __tablename__ = "rj_gamma_semantic_token_swaps_f74"
    __table_args__ = (
        Index("ix_f74_swap_tenant_restyle", "tenant_id", "restyle_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    restyle_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    token_name: str = Field(max_length=128)
    previous_value: str = Field(max_length=256)
    swapped_value: str = Field(max_length=256)
    locked_preserved: bool = Field(default=False)
    created_at: str = Field(max_length=40)
