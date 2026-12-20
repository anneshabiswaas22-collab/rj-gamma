"""SQLModel persistence tables for R30-F62 (Google Slides & M365 SharePoint Live Sync)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class ExternalSyncLinkF62(SQLModel, table=True):
    """Normalized tenant-scoped Google Slides or M365 SharePoint live sync link."""

    __tablename__ = "rj_gamma_external_sync_links_f62"
    __table_args__ = (
        Index("ix_f62_sync_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f62_sync_tenant_status", "tenant_id", "status"),
        Index("ix_f62_sync_tenant_provider", "tenant_id", "provider"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    deck_id: str = Field(max_length=64)
    provider: str = Field(default="google_slides", max_length=32)
    external_file_id: str = Field(max_length=256)
    sync_direction: str = Field(default="bidirectional", max_length=32)
    oauth_scope_csv: str = Field(default="", max_length=1024)
    token_fingerprint_sha256: str = Field(max_length=64)
    conflict_strategy: str = Field(default="last_write_wins", max_length=32)
    dependency_graph_json: str = Field(default="{}")
    sync_signature_hmac: str = Field(max_length=64)
    status: str = Field(default="active", max_length=32)
    version: int = Field(default=1)
    idempotency_key: str = Field(max_length=128)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class ExternalSyncRevisionF62(SQLModel, table=True):
    """Child revision log emitted on each R30-F62 external sync operation."""

    __tablename__ = "rj_gamma_external_sync_revisions_f62"
    __table_args__ = (
        Index("ix_f62_rev_tenant_link", "tenant_id", "sync_link_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    sync_link_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    direction: str = Field(default="push", max_length=32)
    slides_changed_count: int = Field(default=0)
    diff_summary_json: str = Field(default="{}")
    payload_sha256: str = Field(max_length=64)
    synced_at: str = Field(max_length=40)
