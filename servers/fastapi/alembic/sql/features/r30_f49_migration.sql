-- Idempotent SQL DDL migration for R30-F49 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_abm_batch_jobs_f49 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	campaign_name VARCHAR(128) NOT NULL, 
	template_id VARCHAR(64) NOT NULL, 
	pages_per_deck INTEGER NOT NULL, 
	deck_count INTEGER NOT NULL, 
	cached_slots_used BOOLEAN NOT NULL, 
	estimated_duration_sec FLOAT NOT NULL, 
	throughput_decks_per_min FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f49_job_tenant_idem ON rj_gamma_abm_batch_jobs_f49 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f49_job_tenant_status ON rj_gamma_abm_batch_jobs_f49 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_abm_batch_jobs_f49_tenant_id ON rj_gamma_abm_batch_jobs_f49 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_abm_deck_items_f49 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	job_id VARCHAR(64) NOT NULL, 
	prospect_domain VARCHAR(255) NOT NULL, 
	variables_json VARCHAR NOT NULL, 
	render_status VARCHAR(32) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f49_deck_tenant_job ON rj_gamma_abm_deck_items_f49 (tenant_id, job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_abm_deck_items_f49_tenant_id ON rj_gamma_abm_deck_items_f49 (tenant_id);
