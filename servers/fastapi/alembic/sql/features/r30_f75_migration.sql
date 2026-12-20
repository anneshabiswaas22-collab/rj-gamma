-- Idempotent SQL DDL migration for R30-F75 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_deck_cost_ledger_f75 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	job_id VARCHAR(64) NOT NULL, 
	model_tier VARCHAR(32) NOT NULL, 
	deck_count INTEGER NOT NULL, 
	unit_cost_usd FLOAT NOT NULL, 
	total_cost_usd FLOAT NOT NULL, 
	ledger_hmac VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f75_ledger_tenant_job ON rj_gamma_deck_cost_ledger_f75 (tenant_id, job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_deck_cost_ledger_f75_tenant_id ON rj_gamma_deck_cost_ledger_f75 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_headless_jobs_f75 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	batch_name VARCHAR(160) NOT NULL, 
	deck_count INTEGER NOT NULL, 
	model_tier VARCHAR(32) NOT NULL, 
	tenant_budget_cap_usd FLOAT NOT NULL, 
	estimated_cost_usd FLOAT NOT NULL, 
	queue_name VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f75_job_tenant_idem ON rj_gamma_headless_jobs_f75 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f75_job_tenant_status ON rj_gamma_headless_jobs_f75 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_headless_jobs_f75_tenant_id ON rj_gamma_headless_jobs_f75 (tenant_id);
