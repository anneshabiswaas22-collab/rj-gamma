-- Idempotent SQL DDL migration for R30-F46 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_scqa_outline_nodes_f46 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	outline_id VARCHAR(64) NOT NULL, 
	node_key VARCHAR(64) NOT NULL, 
	parent_key VARCHAR(64), 
	action_title VARCHAR(512) NOT NULL, 
	pillar VARCHAR(32) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f46_nodes_tenant_outline ON rj_gamma_scqa_outline_nodes_f46 (tenant_id, outline_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_scqa_outline_nodes_f46_tenant_id ON rj_gamma_scqa_outline_nodes_f46 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_scqa_outlines_f46 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_title VARCHAR(256) NOT NULL, 
	deck_mode VARCHAR(32) NOT NULL, 
	situation VARCHAR NOT NULL, 
	complication VARCHAR NOT NULL, 
	question VARCHAR NOT NULL, 
	answer VARCHAR NOT NULL, 
	action_titles_json VARCHAR NOT NULL, 
	acceptance_score_pct FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f46_scqa_tenant_idem ON rj_gamma_scqa_outlines_f46 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f46_scqa_tenant_status ON rj_gamma_scqa_outlines_f46 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_scqa_outlines_f46_tenant_id ON rj_gamma_scqa_outlines_f46 (tenant_id);
