-- Idempotent SQL DDL migration for R30-F21 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_edge_cache_policies_f21 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    version INTEGER NOT NULL DEFAULT 1,
    origin_path VARCHAR(256) NOT NULL,
    ttl_seconds INTEGER NOT NULL DEFAULT 60,
    swr_seconds INTEGER NOT NULL DEFAULT 300,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f21_tenant_status ON rj_gamma_edge_cache_policies_f21 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_edge_cache_metrics_f21 (
    id VARCHAR(64) PRIMARY KEY,
    policy_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    surrogate_key VARCHAR(128) NOT NULL,
    etag_sha256 VARCHAR(64) NOT NULL,
    edge_latency_ms REAL NOT NULL DEFAULT 0.0,
    cache_status VARCHAR(32) NOT NULL DEFAULT 'HIT',
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f21_metrics_tenant_policy ON rj_gamma_edge_cache_metrics_f21 (tenant_id, policy_id);
