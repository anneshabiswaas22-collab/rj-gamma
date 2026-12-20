-- Idempotent SQL DDL migration for R30-F60 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_arch_diagram_blocks_f60 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	dialect VARCHAR(32) NOT NULL, 
	source_dsl VARCHAR NOT NULL, 
	svg_sha256 VARCHAR(64) NOT NULL, 
	ooxml_vector_ready BOOLEAN NOT NULL, 
	node_count INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f60_diagram_tenant_idem ON rj_gamma_arch_diagram_blocks_f60 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f60_diagram_tenant_status ON rj_gamma_arch_diagram_blocks_f60 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_arch_diagram_blocks_f60_tenant_id ON rj_gamma_arch_diagram_blocks_f60 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_diagram_render_artifacts_f60 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	diagram_block_id VARCHAR(64) NOT NULL, 
	export_format VARCHAR(32) NOT NULL, 
	artifact_sha256 VARCHAR(64) NOT NULL, 
	byte_size INTEGER NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f60_artifact_tenant_block ON rj_gamma_diagram_render_artifacts_f60 (tenant_id, diagram_block_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_diagram_render_artifacts_f60_tenant_id ON rj_gamma_diagram_render_artifacts_f60 (tenant_id);
