-- Idempotent SQL DDL migration for R30-F16 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_api_key_grants_f16 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'FROZEN',
    version INTEGER NOT NULL DEFAULT 1,
    sdk_language VARCHAR(32) NOT NULL,
    contract_version VARCHAR(32) NOT NULL DEFAULT '1.0.0',
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f16_tenant_status ON rj_gamma_api_key_grants_f16 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_sdk_artifacts_f16 (
    id VARCHAR(64) PRIMARY KEY,
    grant_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    language VARCHAR(32) NOT NULL,
    package_name VARCHAR(128) NOT NULL,
    schema_sha256 VARCHAR(64) NOT NULL,
    codegen_manifest_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f16_artifacts_tenant_grant ON rj_gamma_sdk_artifacts_f16 (tenant_id, grant_id);
