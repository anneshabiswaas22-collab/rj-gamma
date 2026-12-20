-- Idempotent SQL DDL migration for R30-F71 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_slide_dropoff_loops_f71 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(128) NOT NULL, 
	dropoff_threshold_pct FLOAT NOT NULL, 
	weak_slide_count INTEGER NOT NULL, 
	avg_dwell_seconds FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f71_loop_tenant_idem ON rj_gamma_slide_dropoff_loops_f71 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f71_loop_tenant_status ON rj_gamma_slide_dropoff_loops_f71 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_dropoff_loops_f71_tenant_id ON rj_gamma_slide_dropoff_loops_f71 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_slide_dwell_metrics_f71 (
	id VARCHAR(64) NOT NULL, 
	loop_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	dwell_seconds FLOAT NOT NULL, 
	dropoff_pct FLOAT NOT NULL, 
	needs_rewrite BOOLEAN NOT NULL, 
	rewrite_recommendation VARCHAR(512) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f71_metric_tenant_loop ON rj_gamma_slide_dwell_metrics_f71 (tenant_id, loop_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_dwell_metrics_f71_tenant_id ON rj_gamma_slide_dwell_metrics_f71 (tenant_id);
