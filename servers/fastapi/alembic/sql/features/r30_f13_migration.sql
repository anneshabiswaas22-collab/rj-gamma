-- Idempotent SQL DDL migration for R30-F13 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_cloudevents_outbox_f13 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'QUEUED',
    version INTEGER NOT NULL DEFAULT 1,
    workflow_id VARCHAR(128) NOT NULL,
    target_url TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f13_tenant_status ON rj_gamma_cloudevents_outbox_f13 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_workflow_bridges_f13 (
    id VARCHAR(64) PRIMARY KEY,
    outbox_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    delivery_seq INTEGER NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at VARCHAR(40),
    dlq_reason TEXT,
    cloudevent_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f13_bridges_tenant_outbox ON rj_gamma_workflow_bridges_f13 (tenant_id, outbox_id);
