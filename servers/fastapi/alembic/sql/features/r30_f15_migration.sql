-- Idempotent SQL DDL migration for R30-F15 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_ci_quality_snapshots_f15 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'PASSED',
    version INTEGER NOT NULL DEFAULT 1,
    suite_name VARCHAR(128) NOT NULL,
    breaking_drift_count INTEGER NOT NULL DEFAULT 0,
    idor_violations_count INTEGER NOT NULL DEFAULT 0,
    pipeline_runtime_seconds REAL NOT NULL DEFAULT 0.0,
    is_deleted BOOLEAN NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f15_tenant_status ON rj_gamma_ci_quality_snapshots_f15 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_ci_drift_findings_f15 (
    id VARCHAR(64) PRIMARY KEY,
    snapshot_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    finding_type VARCHAR(64) NOT NULL,
    severity VARCHAR(32) NOT NULL,
    path_key VARCHAR(256) NOT NULL,
    detail TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f15_findings_tenant_snap ON rj_gamma_ci_drift_findings_f15 (tenant_id, snapshot_id);
