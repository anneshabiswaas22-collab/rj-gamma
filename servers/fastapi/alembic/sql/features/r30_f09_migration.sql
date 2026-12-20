-- Idempotent SQL DDL migration for R30-F09 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_reliability_incidents_f09 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    version INTEGER NOT NULL DEFAULT 1,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f09_tenant_status ON rj_gamma_reliability_incidents_f09 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_rebac_tuples_f09 (
    id VARCHAR(64) PRIMARY KEY,
    policy_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    object_type VARCHAR(64) NOT NULL,
    object_id VARCHAR(128) NOT NULL,
    relation VARCHAR(64) NOT NULL,
    subject_id VARCHAR(128) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, policy_id, object_type, object_id, relation, subject_id)
);

CREATE INDEX IF NOT EXISTS ix_f09_tup_tenant_obj ON rj_gamma_rebac_tuples_f09 (tenant_id, object_type, object_id);
