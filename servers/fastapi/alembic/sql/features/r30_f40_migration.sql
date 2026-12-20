-- Idempotent SQL DDL migration for R30-F40 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_platform_handoff_events_f40 (
	id VARCHAR(128) NOT NULL, 
	integration_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	source_repo VARCHAR(16) NOT NULL, 
	target_repo VARCHAR(16) NOT NULL, 
	event_topic VARCHAR(128) NOT NULL, 
	standalone_ok BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f40_hnd_tenant_int ON rj_gamma_platform_handoff_events_f40 (tenant_id, integration_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_platform_handoff_events_f40_integration_id ON rj_gamma_platform_handoff_events_f40 (integration_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_platform_handoff_events_f40_tenant_id ON rj_gamma_platform_handoff_events_f40 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_platform_integration_f40 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	platform_id VARCHAR(16) NOT NULL, 
	sdk_version VARCHAR(64) NOT NULL, 
	standalone_verified BOOLEAN NOT NULL, 
	participants_json VARCHAR NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f40_tenant_idem ON rj_gamma_platform_integration_f40 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f40_tenant_status ON rj_gamma_platform_integration_f40 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_platform_integration_f40_idempotency_key ON rj_gamma_platform_integration_f40 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_platform_integration_f40_status ON rj_gamma_platform_integration_f40 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_platform_integration_f40_tenant_id ON rj_gamma_platform_integration_f40 (tenant_id);
