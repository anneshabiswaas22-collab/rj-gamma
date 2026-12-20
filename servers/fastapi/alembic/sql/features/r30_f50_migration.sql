-- Idempotent SQL DDL migration for R30-F50 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_pdf_print_jobs_f50 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_count INTEGER NOT NULL, 
	color_profile VARCHAR(32) NOT NULL, 
	pdf_standard VARCHAR(32) NOT NULL, 
	zero_disk_streaming BOOLEAN NOT NULL, 
	r01_grpc_endpoint VARCHAR(128) NOT NULL, 
	local_browser_fallback BOOLEAN NOT NULL, 
	render_latency_ms FLOAT NOT NULL, 
	pdf_sha256 VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f50_pdf_tenant_idem ON rj_gamma_pdf_print_jobs_f50 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f50_pdf_tenant_status ON rj_gamma_pdf_print_jobs_f50 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_pdf_print_jobs_f50_tenant_id ON rj_gamma_pdf_print_jobs_f50 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_pdf_ua2_audit_f50 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	job_id VARCHAR(64) NOT NULL, 
	tagged_structure_valid BOOLEAN NOT NULL, 
	cmyk_profile_embedded BOOLEAN NOT NULL, 
	ada_wcag_aa_passed BOOLEAN NOT NULL, 
	sla_under_400ms BOOLEAN NOT NULL, 
	detail_json VARCHAR NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f50_audit_tenant_job ON rj_gamma_pdf_ua2_audit_f50 (tenant_id, job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_pdf_ua2_audit_f50_tenant_id ON rj_gamma_pdf_ua2_audit_f50 (tenant_id);
