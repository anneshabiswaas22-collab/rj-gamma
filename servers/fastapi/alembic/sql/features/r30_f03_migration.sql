-- Idempotent SQL DDL migration for R30-F03 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_core_f03_state_f03 (
    id VARCHAR(128) PRIMARY KEY NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    status VARCHAR(32) NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    lamport_clock INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    payload_hash VARCHAR(64) NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    degraded_fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f03_state_f03_tenant_id
    ON rj_gamma_core_f03_state_f03 (tenant_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f03_state_f03_idempotency_key
    ON rj_gamma_core_f03_state_f03 (idempotency_key);

CREATE TABLE IF NOT EXISTS rj_gamma_core_f03_delta_f03 (
    id VARCHAR(128) PRIMARY KEY NOT NULL,
    binding_id VARCHAR(128) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    lamport_clock INTEGER NOT NULL,
    delta_json TEXT NOT NULL,
    checksum VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f03_delta_f03_binding_id
    ON rj_gamma_core_f03_delta_f03 (binding_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f03_delta_f03_tenant_id
    ON rj_gamma_core_f03_delta_f03 (tenant_id);
