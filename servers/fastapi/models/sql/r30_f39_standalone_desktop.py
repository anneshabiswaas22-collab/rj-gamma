"""Layer 1 SQLModel persistence models for R30-F39 (Standalone Desktop Application)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaDesktopDeviceSyncF39(SQLModel, table=True):
    __tablename__ = "rj_gamma_desktop_device_sync_f39"
    __table_args__ = (
        Index("ix_r30_f39_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f39_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="SYNCED", index=True, max_length=32)
    version: int = Field(default=1)
    platform_os: str = Field(max_length=32)
    app_version: str = Field(max_length=64)
    airgapped_mode: bool = Field(default=False)
    delta_cursor: int = Field(default=0)
    keychain_bound: bool = Field(default=True)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaDesktopWatcherEventF39(SQLModel, table=True):
    __tablename__ = "rj_gamma_desktop_watcher_events_f39"
    __table_args__ = (
        Index("ix_r30_f39_watcher_tenant_device", "tenant_id", "device_id"),
        Index("ix_r30_f39_watcher_tenant_hash", "tenant_id", "file_hash_sha256"),
    )

    id: str = Field(primary_key=True, max_length=128)
    device_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    file_hash_sha256: str = Field(max_length=64)
    event_kind: str = Field(max_length=32)
    reconciled: bool = Field(default=False)
    created_at: str = Field(max_length=64)
