-- Idempotent SQL DDL migration for R30-F23 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_exec_dashboards_f23 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    version INTEGER NOT NULL DEFAULT 1,
    dashboard_name VARCHAR(128) NOT NULL,
    embed_token_hmac VARCHAR(64) NOT NULL,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f23_tenant_status ON rj_gamma_exec_dashboards_f23 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_dashboard_widgets_f23 (
    id VARCHAR(64) PRIMARY KEY,
    dashboard_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    widget_key VARCHAR(128) NOT NULL,
    metric_type VARCHAR(64) NOT NULL,
    depends_on_json TEXT NOT NULL,
    config_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f23_widgets_tenant_dash ON rj_gamma_dashboard_widgets_f23 (tenant_id, dashboard_id);
