-- Idempotent SQL DDL migration for R30-F33 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_i18n_message_keys_f33 (
	id VARCHAR(128) NOT NULL, 
	bundle_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	msg_key VARCHAR(256) NOT NULL, 
	icu_template VARCHAR NOT NULL, 
	validated BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f33_key_tenant_bundle ON rj_gamma_i18n_message_keys_f33 (tenant_id, bundle_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_i18n_message_keys_f33_bundle_id ON rj_gamma_i18n_message_keys_f33 (bundle_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_i18n_message_keys_f33_tenant_id ON rj_gamma_i18n_message_keys_f33 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_i18n_override_bundles_f33 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	locale VARCHAR(32) NOT NULL, 
	text_direction VARCHAR(8) NOT NULL, 
	compliance_region VARCHAR(16) NOT NULL, 
	messages_json VARCHAR NOT NULL, 
	gzip_bytes INTEGER NOT NULL, 
	bundle_sha256 VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f33_tenant_idem ON rj_gamma_i18n_override_bundles_f33 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f33_tenant_status ON rj_gamma_i18n_override_bundles_f33 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_i18n_override_bundles_f33_idempotency_key ON rj_gamma_i18n_override_bundles_f33 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_i18n_override_bundles_f33_locale ON rj_gamma_i18n_override_bundles_f33 (locale);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_i18n_override_bundles_f33_status ON rj_gamma_i18n_override_bundles_f33 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_i18n_override_bundles_f33_tenant_id ON rj_gamma_i18n_override_bundles_f33 (tenant_id);
