-- Idempotent SQL DDL migration for R30-F25 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_feature_flags_f25 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    version INTEGER NOT NULL DEFAULT 1,
    flag_key VARCHAR(128) NOT NULL,
    rollout_percentage INTEGER NOT NULL DEFAULT 0,
    kill_switch BOOLEAN NOT NULL DEFAULT 0,
    is_deleted BOOLEAN NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f25_tenant_key ON rj_gamma_feature_flags_f25 (tenant_id, flag_key);

CREATE TABLE IF NOT EXISTS rj_gamma_flag_evaluations_f25 (
    id VARCHAR(64) PRIMARY KEY,
    flag_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    subject_key VARCHAR(128) NOT NULL,
    bucket_value INTEGER NOT NULL DEFAULT 0,
    enabled BOOLEAN NOT NULL DEFAULT 0,
    reason VARCHAR(64) NOT NULL,
    eval_ms REAL NOT NULL DEFAULT 0.0,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f25_eval_tenant_flag ON rj_gamma_flag_evaluations_f25 (tenant_id, flag_id);
