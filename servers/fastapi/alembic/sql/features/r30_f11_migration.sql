-- Idempotent SQL DDL migration for R30-F11 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_telemetry_slo_windows_f11 (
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

CREATE INDEX IF NOT EXISTS ix_f11_tenant_status ON rj_gamma_telemetry_slo_windows_f11 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_telemetry_spans_f11 (
    id VARCHAR(64) PRIMARY KEY,
    window_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    trace_id VARCHAR(128) NOT NULL,
    service_name VARCHAR(128) NOT NULL,
    latency_ms REAL NOT NULL,
    status_code INTEGER NOT NULL,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    sampled_reason VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f11_spans_tenant_window ON rj_gamma_telemetry_spans_f11 (tenant_id, window_id);
