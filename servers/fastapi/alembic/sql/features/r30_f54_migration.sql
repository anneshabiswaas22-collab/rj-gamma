-- Idempotent SQL DDL migration for R30-F54 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_glossary_term_locks_f54 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	job_id VARCHAR(64) NOT NULL, 
	source_term VARCHAR(256) NOT NULL, 
	locked_target_term VARCHAR(256) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f54_glossary_tenant_job ON rj_gamma_glossary_term_locks_f54 (tenant_id, job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_glossary_term_locks_f54_tenant_id ON rj_gamma_glossary_term_locks_f54 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_slide_translation_jobs_f54 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	source_lang VARCHAR(16) NOT NULL, 
	target_lang VARCHAR(16) NOT NULL, 
	slide_count INTEGER NOT NULL, 
	rtl_mirrored BOOLEAN NOT NULL, 
	f45_reflow_applied BOOLEAN NOT NULL, 
	glossary_terms_locked INTEGER NOT NULL, 
	text_expansion_pct FLOAT NOT NULL, 
	translation_latency_sec FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f54_translation_tenant_idem ON rj_gamma_slide_translation_jobs_f54 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f54_translation_tenant_status ON rj_gamma_slide_translation_jobs_f54 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_translation_jobs_f54_tenant_id ON rj_gamma_slide_translation_jobs_f54 (tenant_id);
