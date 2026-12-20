-- Idempotent SQL DDL migration for R30-F20 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_billing_entitlements_f20 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    version INTEGER NOT NULL DEFAULT 1,
    plan_tier VARCHAR(32) NOT NULL DEFAULT 'PRO',
    monthly_quota INTEGER NOT NULL DEFAULT 1000,
    used_units INTEGER NOT NULL DEFAULT 0,
    is_deleted BOOLEAN NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f20_tenant_status ON rj_gamma_billing_entitlements_f20 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_billing_usage_ledger_f20 (
    id VARCHAR(64) PRIMARY KEY,
    entitlement_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    meter_name VARCHAR(64) NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL DEFAULT 0,
    idempotency_event_id VARCHAR(128) NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f20_ledger_tenant_ent ON rj_gamma_billing_usage_ledger_f20 (tenant_id, entitlement_id);
