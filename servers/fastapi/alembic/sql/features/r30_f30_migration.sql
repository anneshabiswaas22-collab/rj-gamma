-- Idempotent SQL DDL migration for R30-F30 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_ocr_blocks_f30 (
	id VARCHAR(128) NOT NULL, 
	job_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	page_number INTEGER NOT NULL, 
	block_type VARCHAR(32) NOT NULL, 
	text_content VARCHAR NOT NULL, 
	bbox_json VARCHAR NOT NULL, 
	confidence FLOAT NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f30_blk_tenant_job ON rj_gamma_ocr_blocks_f30 (tenant_id, job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ocr_blocks_f30_job_id ON rj_gamma_ocr_blocks_f30 (job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ocr_blocks_f30_tenant_id ON rj_gamma_ocr_blocks_f30 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_ocr_extraction_jobs_f30 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	filename VARCHAR(256) NOT NULL, 
	mime_type VARCHAR(128) NOT NULL, 
	ocr_engine VARCHAR(64) NOT NULL, 
	page_count INTEGER NOT NULL, 
	avg_confidence FLOAT NOT NULL, 
	doc_sha256 VARCHAR(64) NOT NULL, 
	markdown_output VARCHAR NOT NULL, 
	payload_json VARCHAR NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f30_tenant_idem ON rj_gamma_ocr_extraction_jobs_f30 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f30_tenant_status ON rj_gamma_ocr_extraction_jobs_f30 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ocr_extraction_jobs_f30_idempotency_key ON rj_gamma_ocr_extraction_jobs_f30 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ocr_extraction_jobs_f30_status ON rj_gamma_ocr_extraction_jobs_f30 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ocr_extraction_jobs_f30_tenant_id ON rj_gamma_ocr_extraction_jobs_f30 (tenant_id);
