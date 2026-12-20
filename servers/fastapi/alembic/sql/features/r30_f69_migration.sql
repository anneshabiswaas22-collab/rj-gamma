-- Idempotent SQL DDL migration for R30-F69 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_distilled_slide_nodes_f69 (
	id VARCHAR(64) NOT NULL, 
	pipeline_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	slide_order INTEGER NOT NULL, 
	heading VARCHAR(200) NOT NULL, 
	summary_text VARCHAR NOT NULL, 
	source_citation_ref VARCHAR(160) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f69_node_tenant_pipeline ON rj_gamma_distilled_slide_nodes_f69 (tenant_id, pipeline_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_distilled_slide_nodes_f69_tenant_id ON rj_gamma_distilled_slide_nodes_f69 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_ingest_pipelines_f69 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	source_type VARCHAR(32) NOT NULL, 
	source_filename VARCHAR(255) NOT NULL, 
	source_sha256 VARCHAR(64) NOT NULL, 
	ephemeral_retention BOOLEAN NOT NULL, 
	slide_count INTEGER NOT NULL, 
	citation_anchor_count INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f69_pipeline_tenant_idem ON rj_gamma_ingest_pipelines_f69 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f69_pipeline_tenant_status ON rj_gamma_ingest_pipelines_f69 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ingest_pipelines_f69_tenant_id ON rj_gamma_ingest_pipelines_f69 (tenant_id);
