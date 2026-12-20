-- Idempotent SQL DDL migration for R30-F48 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_pptx_chart_compiles_f48 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_id VARCHAR(64) NOT NULL, 
	chart_type VARCHAR(32) NOT NULL, 
	native_ooxml_editable BOOLEAN NOT NULL, 
	svg_fallback_used BOOLEAN NOT NULL, 
	chart_xml_sha256 VARCHAR(64) NOT NULL, 
	embedded_xlsx_sha256 VARCHAR(64) NOT NULL, 
	compiled_xml_snippet VARCHAR NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f48_chart_tenant_idem ON rj_gamma_pptx_chart_compiles_f48 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f48_chart_tenant_status ON rj_gamma_pptx_chart_compiles_f48 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_pptx_chart_compiles_f48_tenant_id ON rj_gamma_pptx_chart_compiles_f48 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_pptx_chart_series_f48 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	compile_id VARCHAR(64) NOT NULL, 
	series_name VARCHAR(128) NOT NULL, 
	categories_json VARCHAR NOT NULL, 
	values_json VARCHAR NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f48_series_tenant_compile ON rj_gamma_pptx_chart_series_f48 (tenant_id, compile_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_pptx_chart_series_f48_tenant_id ON rj_gamma_pptx_chart_series_f48 (tenant_id);
