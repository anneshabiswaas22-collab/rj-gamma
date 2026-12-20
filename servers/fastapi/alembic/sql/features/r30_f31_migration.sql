-- Idempotent SQL DDL migration for R30-F31 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_deployment_drift_events_f31 (
	id VARCHAR(128) NOT NULL, 
	release_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	component VARCHAR(64) NOT NULL, 
	expected_digest VARCHAR(64) NOT NULL, 
	observed_digest VARCHAR(64) NOT NULL, 
	reconciled BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f31_drift_tenant_release ON rj_gamma_deployment_drift_events_f31 (tenant_id, release_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_deployment_drift_events_f31_release_id ON rj_gamma_deployment_drift_events_f31 (release_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_deployment_drift_events_f31_tenant_id ON rj_gamma_deployment_drift_events_f31 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_deployment_release_meta_f31 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	release_tag VARCHAR(128) NOT NULL, 
	chart_version VARCHAR(64) NOT NULL, 
	airgapped_mode BOOLEAN NOT NULL, 
	image_digest_sha256 VARCHAR(64) NOT NULL, 
	helm_values_yaml VARCHAR NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f31_tenant_idem ON rj_gamma_deployment_release_meta_f31 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f31_tenant_status ON rj_gamma_deployment_release_meta_f31 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_deployment_release_meta_f31_idempotency_key ON rj_gamma_deployment_release_meta_f31 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_deployment_release_meta_f31_status ON rj_gamma_deployment_release_meta_f31 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_deployment_release_meta_f31_tenant_id ON rj_gamma_deployment_release_meta_f31 (tenant_id);
