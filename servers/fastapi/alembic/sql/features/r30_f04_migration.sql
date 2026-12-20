-- Idempotent SQL DDL migration for R30-F04 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_core_f04_state_f04 (
    id VARCHAR(64) PRIMARY KEY NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(256) NOT NULL,
    status VARCHAR(32) NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    confidence_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    payload_json TEXT NOT NULL,
    payload_hash VARCHAR(64) NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    degraded_fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f04_state_f04_tenant_id
    ON rj_gamma_core_f04_state_f04 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_core_f04_usage_f04 (
    id VARCHAR(64) PRIMARY KEY NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    resource_id VARCHAR(64) NOT NULL,
    units_consumed INTEGER NOT NULL,
    created_at VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f04_usage_f04_tenant_id
    ON rj_gamma_core_f04_usage_f04 (tenant_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f04_usage_f04_resource_id
    ON rj_gamma_core_f04_usage_f04 (resource_id);
