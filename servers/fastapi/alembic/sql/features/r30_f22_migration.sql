-- Idempotent SQL DDL migration for R30-F22 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_crdt_sessions_f22 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    version INTEGER NOT NULL DEFAULT 1,
    document_id VARCHAR(128) NOT NULL,
    lamport_clock INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f22_tenant_doc ON rj_gamma_crdt_sessions_f22 (tenant_id, document_id);

CREATE TABLE IF NOT EXISTS rj_gamma_crdt_ops_f22 (
    id VARCHAR(64) PRIMARY KEY,
    session_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    actor_id VARCHAR(128) NOT NULL,
    field_path VARCHAR(128) NOT NULL,
    lamport_ts INTEGER NOT NULL DEFAULT 1,
    op_value_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f22_ops_tenant_session ON rj_gamma_crdt_ops_f22 (tenant_id, session_id);
