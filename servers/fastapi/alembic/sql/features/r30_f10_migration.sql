-- Idempotent SQL DDL migration for R30-F10 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_ai_routing_traces_f10 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ROUTED',
    version INTEGER NOT NULL DEFAULT 1,
    selected_model VARCHAR(128) NOT NULL,
    dlp_findings_count INTEGER NOT NULL DEFAULT 0,
    is_deleted BOOLEAN NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f10_tenant_status ON rj_gamma_ai_routing_traces_f10 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_ai_dlp_ledger_f10 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    trace_id VARCHAR(64) NOT NULL,
    selected_model VARCHAR(128) NOT NULL,
    prompt_tokens INTEGER NOT NULL,
    estimated_cost_usd REAL NOT NULL,
    router_overhead_ms REAL NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f10_ledger_tenant_created ON rj_gamma_ai_dlp_ledger_f10 (tenant_id, created_at);
