-- Idempotent SQL DDL migration for R30-F07 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_core_f07_state_f07 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'PUBLISHED',
    version INTEGER NOT NULL DEFAULT 1,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f07_tenant_status ON rj_gamma_core_f07_state_f07 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_core_f07_deliveries (
    id VARCHAR(64) PRIMARY KEY,
    deck_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    delivery_key VARCHAR(128) NOT NULL,
    target_url TEXT NOT NULL,
    event_type VARCHAR(128) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'QUEUED',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at VARCHAR(40),
    payload_json TEXT NOT NULL,
    checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, delivery_key)
);

CREATE INDEX IF NOT EXISTS ix_f07_del_tenant_deck ON rj_gamma_core_f07_deliveries (tenant_id, deck_id);
