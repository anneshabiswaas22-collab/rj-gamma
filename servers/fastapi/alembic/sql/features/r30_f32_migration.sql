-- Idempotent SQL DDL migration for R30-F32 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_installed_extensions_f32 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	plugin_slug VARCHAR(128) NOT NULL, 
	plugin_version VARCHAR(64) NOT NULL, 
	hook_event VARCHAR(128) NOT NULL, 
	capabilities_json VARCHAR NOT NULL, 
	manifest_sha256 VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f32_tenant_idem ON rj_gamma_installed_extensions_f32 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f32_tenant_status ON rj_gamma_installed_extensions_f32 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_installed_extensions_f32_idempotency_key ON rj_gamma_installed_extensions_f32 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_installed_extensions_f32_plugin_slug ON rj_gamma_installed_extensions_f32 (plugin_slug);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_installed_extensions_f32_status ON rj_gamma_installed_extensions_f32 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_installed_extensions_f32_tenant_id ON rj_gamma_installed_extensions_f32 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_plugin_execution_log_f32 (
	id VARCHAR(128) NOT NULL, 
	extension_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	hook_event VARCHAR(128) NOT NULL, 
	allowed BOOLEAN NOT NULL, 
	cold_start_ms FLOAT NOT NULL, 
	payload_sha256 VARCHAR(64) NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f32_exec_tenant_ext ON rj_gamma_plugin_execution_log_f32 (tenant_id, extension_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_plugin_execution_log_f32_extension_id ON rj_gamma_plugin_execution_log_f32 (extension_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_plugin_execution_log_f32_tenant_id ON rj_gamma_plugin_execution_log_f32 (tenant_id);
