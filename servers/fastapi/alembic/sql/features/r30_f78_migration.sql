-- Idempotent SQL DDL migration for R30-F78 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_qbr_anomaly_flags_f78 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	run_id VARCHAR(64) NOT NULL, 
	metric_name VARCHAR(128) NOT NULL, 
	variance_pct FLOAT NOT NULL, 
	severity VARCHAR(16) NOT NULL, 
	cfo_highlighted BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f78_anomaly_tenant_run ON rj_gamma_qbr_anomaly_flags_f78 (tenant_id, run_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_qbr_anomaly_flags_f78_run_id ON rj_gamma_qbr_anomaly_flags_f78 (run_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_qbr_anomaly_flags_f78_tenant_id ON rj_gamma_qbr_anomaly_flags_f78 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_qbr_refresh_runs_f78 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	deck_id VARCHAR(128) NOT NULL, 
	fiscal_quarter VARCHAR(32) NOT NULL, 
	cron_schedule VARCHAR(64) NOT NULL, 
	hitl_draft_only BOOLEAN NOT NULL, 
	anomaly_threshold_pct FLOAT NOT NULL, 
	anomaly_count INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	report_sha256 VARCHAR(64) NOT NULL, 
	signature_hmac VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	version INTEGER NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f78_run_tenant_deck ON rj_gamma_qbr_refresh_runs_f78 (tenant_id, deck_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f78_run_tenant_idem ON rj_gamma_qbr_refresh_runs_f78 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f78_run_tenant_status ON rj_gamma_qbr_refresh_runs_f78 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_qbr_refresh_runs_f78_tenant_id ON rj_gamma_qbr_refresh_runs_f78 (tenant_id);
