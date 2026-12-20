-- Idempotent SQL DDL migration for R30-F08 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_core_f08_state_f08 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    version INTEGER NOT NULL DEFAULT 1,
    abi_version VARCHAR(32) NOT NULL DEFAULT '1.0',
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f08_tenant_status ON rj_gamma_core_f08_state_f08 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_core_f08_policies (
    id VARCHAR(64) PRIMARY KEY,
    template_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    capability_scope VARCHAR(128) NOT NULL,
    max_cpu_ms INTEGER NOT NULL,
    max_memory_mb INTEGER NOT NULL,
    policy_hash VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f08_pol_tenant_tpl ON rj_gamma_core_f08_policies (tenant_id, template_id);
