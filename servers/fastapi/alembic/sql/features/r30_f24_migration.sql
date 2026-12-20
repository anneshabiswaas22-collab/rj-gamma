-- Idempotent SQL DDL migration for R30-F24 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_pdf_export_jobs_f24 (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'READY',
    version INTEGER NOT NULL DEFAULT 1,
    report_title VARCHAR(160) NOT NULL,
    pdf_standard VARCHAR(32) NOT NULL DEFAULT 'PDF/A-2b',
    page_count INTEGER NOT NULL DEFAULT 1,
    payload_json TEXT NOT NULL,
    audit_checksum VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f24_tenant_status ON rj_gamma_pdf_export_jobs_f24 (tenant_id, status);

CREATE TABLE IF NOT EXISTS rj_gamma_pdf_export_artifacts_f24 (
    id VARCHAR(64) PRIMARY KEY,
    job_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    artifact_uri TEXT NOT NULL,
    content_sha256 VARCHAR(64) NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    brand_theme_id VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_f24_artifacts_tenant_job ON rj_gamma_pdf_export_artifacts_f24 (tenant_id, job_id);
