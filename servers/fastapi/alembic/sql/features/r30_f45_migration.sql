-- Idempotent SQL DDL migration for R30-F45 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_layout_constraints_f45 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_id VARCHAR(64) NOT NULL, 
	canvas_width_px INTEGER NOT NULL, 
	canvas_height_px INTEGER NOT NULL, 
	boxes_json VARCHAR NOT NULL, 
	overflow_detected BOOLEAN NOT NULL, 
	auto_tighten_applied BOOLEAN NOT NULL, 
	auto_split_slides INTEGER NOT NULL, 
	overflow_pct FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f45_layout_tenant_idem ON rj_gamma_layout_constraints_f45 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f45_layout_tenant_status ON rj_gamma_layout_constraints_f45 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_layout_constraints_f45_tenant_id ON rj_gamma_layout_constraints_f45 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_layout_solve_runs_f45 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	constraint_id VARCHAR(64) NOT NULL, 
	solver_engine VARCHAR(64) NOT NULL, 
	overflow_before_pct FLOAT NOT NULL, 
	overflow_after_pct FLOAT NOT NULL, 
	auto_split_count INTEGER NOT NULL, 
	solve_duration_ms FLOAT NOT NULL, 
	detail_json VARCHAR NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f45_solve_tenant_constraint ON rj_gamma_layout_solve_runs_f45 (tenant_id, constraint_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_layout_solve_runs_f45_tenant_id ON rj_gamma_layout_solve_runs_f45 (tenant_id);
