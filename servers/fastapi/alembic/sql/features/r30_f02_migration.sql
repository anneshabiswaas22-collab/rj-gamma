-- Idempotent SQL DDL migration for R30-F02 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_core_f02_state_f02 (
    id VARCHAR(128) PRIMARY KEY NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    status VARCHAR(32) NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    content_cache_key VARCHAR(64) NOT NULL,
    payload_hash VARCHAR(64) NOT NULL,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    degraded_fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f02_state_f02_tenant_id
    ON rj_gamma_core_f02_state_f02 (tenant_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f02_state_f02_idempotency_key
    ON rj_gamma_core_f02_state_f02 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f02_state_f02_status
    ON rj_gamma_core_f02_state_f02 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f02_state_f02_content_cache_key
    ON rj_gamma_core_f02_state_f02 (content_cache_key);

CREATE INDEX IF NOT EXISTS ix_r30_f02_tenant_cache
    ON rj_gamma_core_f02_state_f02 (tenant_id, content_cache_key);

CREATE TABLE IF NOT EXISTS rj_gamma_core_f02_usage_f02 (
    id VARCHAR(128) PRIMARY KEY NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    resource_id VARCHAR(128) NOT NULL,
    tokens_consumed INTEGER NOT NULL,
    slides_compiled INTEGER NOT NULL,
    created_at VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f02_usage_f02_tenant_id
    ON rj_gamma_core_f02_usage_f02 (tenant_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f02_usage_f02_resource_id
    ON rj_gamma_core_f02_usage_f02 (resource_id);

CREATE INDEX IF NOT EXISTS ix_r30_f02_usage_tenant
    ON rj_gamma_core_f02_usage_f02 (tenant_id, resource_id);
