-- Idempotent SQL DDL migration for R30-F66 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_wcag_audits_f66 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	fg_hex VARCHAR(7) NOT NULL, 
	bg_hex VARCHAR(7) NOT NULL, 
	contrast_ratio FLOAT NOT NULL, 
	wcag_aa_passed BOOLEAN NOT NULL, 
	missing_alt_count INTEGER NOT NULL, 
	reading_order_valid BOOLEAN NOT NULL, 
	pdf_ua2_ready BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f66_audit_tenant_idem ON rj_gamma_wcag_audits_f66 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f66_audit_tenant_status ON rj_gamma_wcag_audits_f66 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_wcag_audits_f66_tenant_id ON rj_gamma_wcag_audits_f66 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_wcag_findings_f66 (
	id VARCHAR(64) NOT NULL, 
	audit_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	criterion VARCHAR(32) NOT NULL, 
	severity VARCHAR(16) NOT NULL, 
	auto_fix_suggestion VARCHAR NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f66_finding_tenant_audit ON rj_gamma_wcag_findings_f66 (tenant_id, audit_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_wcag_findings_f66_tenant_id ON rj_gamma_wcag_findings_f66 (tenant_id);
