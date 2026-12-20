-- Idempotent SQL DDL migration for R30-F70 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_brand_kit_extractions_f70 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	brand_name VARCHAR(160) NOT NULL, 
	source_kind VARCHAR(32) NOT NULL, 
	source_locator VARCHAR(512) NOT NULL, 
	primary_font_family VARCHAR(128) NOT NULL, 
	secondary_font_family VARCHAR(128) NOT NULL, 
	dtcg_bundle_json VARCHAR NOT NULL, 
	token_count INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f70_brand_tenant_idem ON rj_gamma_brand_kit_extractions_f70 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f70_brand_tenant_status ON rj_gamma_brand_kit_extractions_f70 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_brand_kit_extractions_f70_tenant_id ON rj_gamma_brand_kit_extractions_f70 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_dtcg_design_tokens_f70 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	extraction_id VARCHAR(64) NOT NULL, 
	token_path VARCHAR(128) NOT NULL, 
	token_type VARCHAR(32) NOT NULL, 
	token_value VARCHAR(256) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f70_token_tenant_extraction ON rj_gamma_dtcg_design_tokens_f70 (tenant_id, extraction_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_dtcg_design_tokens_f70_tenant_id ON rj_gamma_dtcg_design_tokens_f70 (tenant_id);
