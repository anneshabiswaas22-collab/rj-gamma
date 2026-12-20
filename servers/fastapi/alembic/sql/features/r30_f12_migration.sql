-- Idempotent SQL DDL migration for R30-F12 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_mcp_tool_invocations_f12 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'EXECUTED',
    version INTEGER NOT NULL DEFAULT 1,
    tool_name VARCHAR(128) NOT NULL,
    approval_state VARCHAR(32) NOT NULL DEFAULT 'NOT_REQUIRED',
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f12_tenant_status ON rj_gamma_mcp_tool_invocations_f12 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_mcp_tool_schemas_f12 (
    id VARCHAR(64) PRIMARY KEY,
    invocation_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    tool_name VARCHAR(128) NOT NULL,
    schema_digest VARCHAR(64) NOT NULL,
    required_capability VARCHAR(128) NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f12_schemas_tenant_inv ON rj_gamma_mcp_tool_schemas_f12 (tenant_id, invocation_id);
