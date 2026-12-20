-- Idempotent SQL DDL migration for R30-F19 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_onboarding_progress_f19 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'UPLOAD',
    version INTEGER NOT NULL DEFAULT 1,
    current_stage VARCHAR(64) NOT NULL,
    source_format VARCHAR(32) NOT NULL,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f19_tenant_status ON rj_gamma_onboarding_progress_f19 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_imported_templates_f19 (
    id VARCHAR(64) PRIMARY KEY,
    progress_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    template_slug VARCHAR(128) NOT NULL,
    slide_count INTEGER NOT NULL DEFAULT 1,
    quality_score REAL NOT NULL DEFAULT 1.0,
    structure_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f19_templates_tenant_prog ON rj_gamma_imported_templates_f19 (tenant_id, progress_id);
