-- Idempotent SQL DDL migration for R30-F47 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_brand_lint_findings_f47 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	run_id VARCHAR(64) NOT NULL, 
	slide_id VARCHAR(64) NOT NULL, 
	token_path VARCHAR(128) NOT NULL, 
	found_value VARCHAR(256) NOT NULL, 
	expected_value VARCHAR(256) NOT NULL, 
	fixed BOOLEAN NOT NULL, 
	allowlisted BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f47_finding_tenant_run ON rj_gamma_brand_lint_findings_f47 (tenant_id, run_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_brand_lint_findings_f47_tenant_id ON rj_gamma_brand_lint_findings_f47 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_brand_lint_runs_f47 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	dtcg_tokens_json VARCHAR NOT NULL, 
	allowlist_json VARCHAR NOT NULL, 
	drift_count_before INTEGER NOT NULL, 
	drift_count_after INTEGER NOT NULL, 
	auto_fix_applied BOOLEAN NOT NULL, 
	token_fix_pct FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f47_lint_tenant_idem ON rj_gamma_brand_lint_runs_f47 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f47_lint_tenant_status ON rj_gamma_brand_lint_runs_f47 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_brand_lint_runs_f47_tenant_id ON rj_gamma_brand_lint_runs_f47 (tenant_id);
