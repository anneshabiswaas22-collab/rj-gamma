-- Idempotent SQL DDL migration for R30-F05 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_core_f05_state_f05 (
    id VARCHAR(128) PRIMARY KEY NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    status VARCHAR(32) NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    payload_json TEXT NOT NULL,
    payload_hash VARCHAR(64) NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    degraded_fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f05_state_f05_tenant_id
    ON rj_gamma_core_f05_state_f05 (tenant_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f05_state_f05_idempotency_key
    ON rj_gamma_core_f05_state_f05 (idempotency_key);

CREATE TABLE IF NOT EXISTS rj_gamma_core_f05_audit_f05 (
    id VARCHAR(128) PRIMARY KEY NOT NULL,
    session_id VARCHAR(128) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    step_index INTEGER NOT NULL,
    previous_checksum VARCHAR(64) NOT NULL,
    checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f05_audit_f05_session_id
    ON rj_gamma_core_f05_audit_f05 (session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f05_audit_f05_tenant_id
    ON rj_gamma_core_f05_audit_f05 (tenant_id);
