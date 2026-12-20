-- Idempotent SQL DDL migration for R30-F51 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_vdr_access_logs_f51 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	job_id VARCHAR(64) NOT NULL, 
	viewer_email VARCHAR(254) NOT NULL, 
	nda_accepted BOOLEAN NOT NULL, 
	watermark_tag VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f51_access_tenant_job ON rj_gamma_vdr_access_logs_f51 (tenant_id, job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_vdr_access_logs_f51_tenant_id ON rj_gamma_vdr_access_logs_f51 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_vdr_publish_jobs_f51 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	vdr_room_name VARCHAR(128) NOT NULL, 
	recipient_email VARCHAR(254) NOT NULL, 
	nda_required BOOLEAN NOT NULL, 
	dynamic_watermark_enabled BOOLEAN NOT NULL, 
	r35_online BOOLEAN NOT NULL, 
	fallback_r01_pdf BOOLEAN NOT NULL, 
	publish_latency_ms FLOAT NOT NULL, 
	vdr_share_url VARCHAR(512) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f51_vdr_tenant_idem ON rj_gamma_vdr_publish_jobs_f51 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f51_vdr_tenant_status ON rj_gamma_vdr_publish_jobs_f51 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_vdr_publish_jobs_f51_tenant_id ON rj_gamma_vdr_publish_jobs_f51 (tenant_id);
