-- Idempotent SQL DDL migration for R30-F63 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_financial_chart_models_f63 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	chart_type VARCHAR(32) NOT NULL, 
	currency_code VARCHAR(8) NOT NULL, 
	source_workbook_sha256 VARCHAR(64) NOT NULL, 
	series_payload_json VARCHAR NOT NULL, 
	computed_total_value FLOAT NOT NULL, 
	chart_xml_snippet VARCHAR NOT NULL, 
	dependency_graph_json VARCHAR NOT NULL, 
	integrity_hmac VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f63_chart_tenant_deck ON rj_gamma_financial_chart_models_f63 (tenant_id, deck_id, slide_index);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f63_chart_tenant_idem ON rj_gamma_financial_chart_models_f63 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f63_chart_tenant_status ON rj_gamma_financial_chart_models_f63 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_financial_chart_models_f63_tenant_id ON rj_gamma_financial_chart_models_f63 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_variance_callout_items_f63 (
	id VARCHAR(64) NOT NULL, 
	chart_model_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	label VARCHAR(128) NOT NULL, 
	delta_amount FLOAT NOT NULL, 
	delta_pct FLOAT NOT NULL, 
	direction VARCHAR(16) NOT NULL, 
	callout_text VARCHAR(512) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f63_callout_tenant_model ON rj_gamma_variance_callout_items_f63 (tenant_id, chart_model_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_variance_callout_items_f63_tenant_id ON rj_gamma_variance_callout_items_f63 (tenant_id);
