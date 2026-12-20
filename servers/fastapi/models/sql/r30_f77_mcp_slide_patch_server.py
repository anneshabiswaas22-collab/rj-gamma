"""SQLModel persistence tables for R30-F77 (MCP Deck-Authoring & Slide-Patch Server)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class McpPatchSessionF77(SQLModel, table=True):
    """Normalized tenant-scoped MCP slide-patch authoring session."""

    __tablename__ = "rj_gamma_mcp_patch_sessions_f77"
    __table_args__ = (
        Index("ix_f77_session_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f77_session_tenant_status", "tenant_id", "status"),
        Index("ix_f77_session_tenant_deck", "tenant_id", "deck_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    deck_id: str = Field(max_length=128)
    transport_mode: str = Field(default="stdio", max_length=16)
    oauth_scope: str = Field(max_length=256)
    agent_client_id: str = Field(max_length=128)
    patch_ops_count: int = Field(default=0)
    latency_ms: float = Field(default=0.0)
    status: str = Field(default="applied", max_length=32)
    patch_digest_sha256: str = Field(max_length=64)
    signature_hmac: str = Field(max_length=64)
    idempotency_key: str = Field(max_length=128)
    version: int = Field(default=1)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class McpSlideSnapshotF77(SQLModel, table=True):
    """Immutable pre-patch slide snapshot for undo/rollback safety."""

    __tablename__ = "rj_gamma_mcp_slide_snapshots_f77"
    __table_args__ = (
        Index("ix_f77_snapshot_tenant_session", "tenant_id", "session_id"),
        Index("ix_f77_snapshot_tenant_slide", "tenant_id", "session_id", "slide_index"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    session_id: str = Field(index=True, max_length=64)
    slide_index: int = Field(default=0)
    snapshot_sha256: str = Field(max_length=64)
    is_undo_checkpoint: bool = Field(default=True)
    created_at: str = Field(max_length=40)
