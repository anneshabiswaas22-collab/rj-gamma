-- Idempotent SQL DDL migration for R30-F01 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_core_f01_state_f01 (
    id VARCHAR(128) PRIMARY KEY NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    status VARCHAR(32) NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    payload_hash VARCHAR(64) NOT NULL,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    degraded_fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_r30_f01_tenant_idem
    ON rj_gamma_core_f01_state_f01 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f01_state_f01_tenant_id
    ON rj_gamma_core_f01_state_f01 (tenant_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f01_state_f01_idempotency_key
    ON rj_gamma_core_f01_state_f01 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f01_state_f01_status
    ON rj_gamma_core_f01_state_f01 (status);

CREATE INDEX IF NOT EXISTS ix_r30_f01_tenant_status
    ON rj_gamma_core_f01_state_f01 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_core_f01_checkpoint_f01 (
    id VARCHAR(128) PRIMARY KEY NOT NULL,
    resource_id VARCHAR(128) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    step_index INTEGER NOT NULL,
    status VARCHAR(32) NOT NULL,
    previous_checksum VARCHAR(64) NOT NULL,
    checksum VARCHAR(64) NOT NULL,
    timestamp VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f01_checkpoint_f01_resource_id
    ON rj_gamma_core_f01_checkpoint_f01 (resource_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_core_f01_checkpoint_f01_tenant_id
    ON rj_gamma_core_f01_checkpoint_f01 (tenant_id);

CREATE INDEX IF NOT EXISTS ix_r30_f01_ckpt_tenant_res
    ON rj_gamma_core_f01_checkpoint_f01 (tenant_id, resource_id);
