-- Idempotent SQL DDL migration for R30-F73 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_component_schema_versions_f73 (
	id VARCHAR(64) NOT NULL, 
	component_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	semver VARCHAR(32) NOT NULL, 
	prop_count INTEGER NOT NULL, 
	schema_sha256 VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f73_schema_tenant_component ON rj_gamma_component_schema_versions_f73 (tenant_id, component_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_component_schema_versions_f73_tenant_id ON rj_gamma_component_schema_versions_f73 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_custom_slide_components_f73 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	component_name VARCHAR(160) NOT NULL, 
	semver VARCHAR(32) NOT NULL, 
	sandbox_policy VARCHAR(64) NOT NULL, 
	tsx_source_sha256 VARCHAR(64) NOT NULL, 
	zod_schema_json VARCHAR NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f73_comp_tenant_idem ON rj_gamma_custom_slide_components_f73 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f73_comp_tenant_status ON rj_gamma_custom_slide_components_f73 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_custom_slide_components_f73_tenant_id ON rj_gamma_custom_slide_components_f73 (tenant_id);
