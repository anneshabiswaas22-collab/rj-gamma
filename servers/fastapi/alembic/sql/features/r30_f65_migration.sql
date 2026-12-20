-- Idempotent SQL DDL migration for R30-F65 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_reflow_documents_f65 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	source_format VARCHAR(32) NOT NULL, 
	semantic_ast_json VARCHAR NOT NULL, 
	target_formats_csv VARCHAR(128) NOT NULL, 
	block_count INTEGER NOT NULL, 
	reading_time_sec INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f65_reflow_tenant_idem ON rj_gamma_reflow_documents_f65 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f65_reflow_tenant_status ON rj_gamma_reflow_documents_f65 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_reflow_documents_f65_tenant_id ON rj_gamma_reflow_documents_f65 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_reflow_render_targets_f65 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	reflow_document_id VARCHAR(64) NOT NULL, 
	target_format VARCHAR(32) NOT NULL, 
	viewport_spec VARCHAR(32) NOT NULL, 
	rendered_markup VARCHAR NOT NULL, 
	output_sha256 VARCHAR(64) NOT NULL, 
	byte_size INTEGER NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f65_target_tenant_doc ON rj_gamma_reflow_render_targets_f65 (tenant_id, reflow_document_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_reflow_render_targets_f65_tenant_id ON rj_gamma_reflow_render_targets_f65 (tenant_id);
