-- Idempotent SQL DDL migration for R30-F17 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_storage_partition_catalog_f17 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    version INTEGER NOT NULL DEFAULT 1,
    table_name VARCHAR(128) NOT NULL,
    shard_count INTEGER NOT NULL DEFAULT 16,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f17_tenant_status ON rj_gamma_storage_partition_catalog_f17 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_storage_backups_f17 (
    id VARCHAR(64) PRIMARY KEY,
    catalog_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    partition_key VARCHAR(128) NOT NULL,
    snapshot_uri TEXT NOT NULL,
    checksum_sha256 VARCHAR(64) NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    retention_days INTEGER NOT NULL DEFAULT 30,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f17_backups_tenant_cat ON rj_gamma_storage_backups_f17 (tenant_id, catalog_id);
