"""SQLModel persistence tables for R30-F76 (Offline Tauri Desktop Slide Studio)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class OfflineStudioSessionF76(SQLModel, table=True):
    """Normalized tenant-scoped offline Tauri desktop slide studio session."""

    __tablename__ = "rj_gamma_offline_studio_sessions_f76"
    __table_args__ = (
        Index("ix_f76_session_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f76_session_tenant_sync", "tenant_id", "sync_state"),
        Index("ix_f76_session_tenant_deck", "tenant_id", "deck_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    deck_id: str = Field(index=True, max_length=64)
    device_id: str = Field(max_length=128)
    tauri_app_version: str = Field(max_length=32)
    local_ollama_model: str | None = Field(default=None, max_length=128)
    offline_pptx_sha256: str = Field(max_length=64)
    crdt_vector_clock_json: str = Field(default="{}")
    sync_state: str = Field(default="offline_editing", max_length=32)
    signature_hmac: str = Field(max_length=64)
    idempotency_key: str = Field(max_length=128)
    version: int = Field(default=1)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class OfflineCrdtMergeF76(SQLModel, table=True):
    """Child CRDT slide merge audit record for an offline studio session."""

    __tablename__ = "rj_gamma_offline_crdt_merges_f76"
    __table_args__ = (
        Index("ix_f76_merge_tenant_session", "tenant_id", "session_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    session_id: str = Field(
        index=True,
        foreign_key="rj_gamma_offline_studio_sessions_f76.id",
        max_length=64,
    )
    slide_index: int = Field(default=0)
    conflict_strategy: str = Field(default="lww", max_length=32)
    merged_hash_sha256: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
