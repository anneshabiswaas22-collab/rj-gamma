-- Idempotent SQL DDL migration for R30-F14 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_search_sync_checkpoints_f14 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'SYNCED',
    version INTEGER NOT NULL DEFAULT 1,
    index_name VARCHAR(128) NOT NULL,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f14_tenant_status ON rj_gamma_search_sync_checkpoints_f14 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_search_docs_f14 (
    id VARCHAR(64) PRIMARY KEY,
    checkpoint_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    doc_key VARCHAR(128) NOT NULL,
    title VARCHAR(256) NOT NULL,
    body_text TEXT NOT NULL,
    vector_json TEXT NOT NULL,
    bm25_score REAL NOT NULL DEFAULT 0.0,
    rrf_score REAL NOT NULL DEFAULT 0.0,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f14_docs_tenant_cp ON rj_gamma_search_docs_f14 (tenant_id, checkpoint_id);
