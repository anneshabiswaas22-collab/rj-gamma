-- Idempotent SQL DDL migration for R30-F58 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_cognitive_load_audits_f58 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_count INTEGER NOT NULL, 
	avg_word_count FLOAT NOT NULL, 
	cognitive_load_score FLOAT NOT NULL, 
	overloaded_slides_count INTEGER NOT NULL, 
	recommended_layout_remix VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f58_audit_tenant_idem ON rj_gamma_cognitive_load_audits_f58 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f58_audit_tenant_status ON rj_gamma_cognitive_load_audits_f58 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_cognitive_load_audits_f58_tenant_id ON rj_gamma_cognitive_load_audits_f58 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_slide_density_findings_f58 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	audit_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	word_count INTEGER NOT NULL, 
	density_grade VARCHAR(32) NOT NULL, 
	remix_action VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f58_finding_tenant_audit ON rj_gamma_slide_density_findings_f58 (tenant_id, audit_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_density_findings_f58_tenant_id ON rj_gamma_slide_density_findings_f58 (tenant_id);
