-- Idempotent SQL DDL migration for R30-F56 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_slide_branches_f56 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	branch_name VARCHAR(128) NOT NULL, 
	base_snapshot_hash VARCHAR(64) NOT NULL, 
	head_snapshot_hash VARCHAR(64) NOT NULL, 
	changed_slides_count INTEGER NOT NULL, 
	diff_summary_json VARCHAR NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f56_branch_tenant_idem ON rj_gamma_slide_branches_f56 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f56_branch_tenant_status ON rj_gamma_slide_branches_f56 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_branches_f56_tenant_id ON rj_gamma_slide_branches_f56 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_slide_diff_entries_f56 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	branch_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	change_type VARCHAR(16) NOT NULL, 
	ast_patch_json VARCHAR NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f56_diff_tenant_branch ON rj_gamma_slide_diff_entries_f56 (tenant_id, branch_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_diff_entries_f56_tenant_id ON rj_gamma_slide_diff_entries_f56 (tenant_id);
