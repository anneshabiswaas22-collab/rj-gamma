-- Idempotent SQL DDL migration for R30-F06 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_core_f06_state_f06 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'COMPILED',
    version INTEGER NOT NULL DEFAULT 1,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f06_tenant_status ON rj_gamma_core_f06_state_f06 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_core_f06_segments (
    id VARCHAR(64) PRIMARY KEY,
    export_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    segment_index INTEGER NOT NULL,
    title VARCHAR(256) NOT NULL,
    script_text TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    rrf_score REAL NOT NULL DEFAULT 0.0,
    checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f06_seg_tenant_export ON rj_gamma_core_f06_segments (tenant_id, export_id);
