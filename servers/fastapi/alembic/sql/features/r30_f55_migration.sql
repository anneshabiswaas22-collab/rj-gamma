-- Idempotent SQL DDL migration for R30-F55 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_interactive_web_decks_f55 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	title VARCHAR(160) NOT NULL, 
	sandbox_policy VARCHAR(160) NOT NULL, 
	lcp_ms FLOAT NOT NULL, 
	lcp_under_1200ms BOOLEAN NOT NULL, 
	static_png_fallback_ready BOOLEAN NOT NULL, 
	widget_count INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f55_webdeck_tenant_idem ON rj_gamma_interactive_web_decks_f55 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f55_webdeck_tenant_status ON rj_gamma_interactive_web_decks_f55 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_interactive_web_decks_f55_tenant_id ON rj_gamma_interactive_web_decks_f55 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_web_deck_widgets_f55 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	web_deck_id VARCHAR(64) NOT NULL, 
	widget_type VARCHAR(32) NOT NULL, 
	label VARCHAR(128) NOT NULL, 
	config_json VARCHAR NOT NULL, 
	sandboxed_iframe BOOLEAN NOT NULL, 
	static_png_sha256 VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f55_widget_tenant_deck ON rj_gamma_web_deck_widgets_f55 (tenant_id, web_deck_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_web_deck_widgets_f55_tenant_id ON rj_gamma_web_deck_widgets_f55 (tenant_id);
