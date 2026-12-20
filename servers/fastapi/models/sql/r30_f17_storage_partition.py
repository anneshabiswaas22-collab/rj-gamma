"""Layer 1 SQLModel entities for R30-F17 (Postgres/Object-Store Partitioning & Backup)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaStoragePartitionCatalogF17(SQLModel, table=True):
    """Tenant-scoped partition catalog for Postgres and object-store tables."""

    __tablename__ = "rj_gamma_storage_partition_catalog_f17"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f17_tenant_idem"),
        Index("ix_f17_tenant_status", "tenant_id", "status"),
        Index("ix_f17_tenant_table", "tenant_id", "table_name"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    table_name: str = Field(max_length=128)
    shard_count: int = Field(default=16)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaStorageBackupF17(SQLModel, table=True):
    """Immutable point-in-time object-store backup manifest ledger."""

    __tablename__ = "rj_gamma_storage_backups_f17"
    __table_args__ = (
        Index("ix_f17_backups_tenant_catalog", "tenant_id", "catalog_id"),
        Index("ix_f17_backups_partition_key", "tenant_id", "partition_key"),
    )

    id: str = Field(primary_key=True, max_length=64)
    catalog_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    partition_key: str = Field(max_length=128)
    snapshot_uri: str = Field(max_length=512)
    checksum_sha256: str = Field(max_length=64)
    size_bytes: int = Field(default=0)
    retention_days: int = Field(default=30)
    created_at: str = Field(max_length=40)
