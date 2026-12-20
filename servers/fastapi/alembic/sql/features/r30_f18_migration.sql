-- Idempotent SQL DDL migration for R30-F18 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_security_audit_ledger_f18 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'SEALED',
    version INTEGER NOT NULL DEFAULT 1,
    vault_name VARCHAR(128) NOT NULL,
    key_id VARCHAR(64) NOT NULL,
    nonce_b64 VARCHAR(64) NOT NULL,
    ciphertext_b64 TEXT NOT NULL,
    is_deleted BOOLEAN NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f18_tenant_status ON rj_gamma_security_audit_ledger_f18 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_vault_access_events_f18 (
    id VARCHAR(64) PRIMARY KEY,
    vault_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    actor_subject VARCHAR(128) NOT NULL,
    action VARCHAR(64) NOT NULL,
    allowed BOOLEAN NOT NULL DEFAULT 0,
    decision_ms REAL NOT NULL DEFAULT 0.0,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f18_events_tenant_vault ON rj_gamma_vault_access_events_f18 (tenant_id, vault_id);
