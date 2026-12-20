"""Layer 1 SQLModel persistence models for R30-F34 (Offline-First Responsive PWA & Push Alerts)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaMobileSyncCursorsF34(SQLModel, table=True):
    __tablename__ = "rj_gamma_mobile_sync_cursors_f34"
    __table_args__ = (
        Index("ix_r30_f34_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f34_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="SYNCED", index=True, max_length=32)
    version: int = Field(default=1)
    device_id: str = Field(max_length=128)
    cursor_seq: int = Field(default=0)
    push_endpoint_hash: str = Field(max_length=64)
    pwa_score: int = Field(default=95)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaMobileMutationsF34(SQLModel, table=True):
    __tablename__ = "rj_gamma_mobile_mutations_f34"
    __table_args__ = (Index("ix_r30_f34_mut_tenant_cursor", "tenant_id", "cursor_id"),)

    id: str = Field(primary_key=True, max_length=128)
    cursor_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    client_seq: int = Field(default=1)
    entity_ref: str = Field(max_length=256)
    op_type: str = Field(max_length=32)
    replayed: bool = Field(default=False)
    created_at: str = Field(max_length=64)
