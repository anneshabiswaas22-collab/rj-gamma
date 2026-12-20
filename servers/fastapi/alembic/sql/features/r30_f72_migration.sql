-- Idempotent SQL DDL migration for R30-F72 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_redaction_entities_f72 (
	id VARCHAR(64) NOT NULL, 
	clone_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	entity_type VARCHAR(32) NOT NULL, 
	replacement_token VARCHAR(160) NOT NULL, 
	occurrence_count INTEGER NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f72_entity_tenant_clone ON rj_gamma_redaction_entities_f72 (tenant_id, clone_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_redaction_entities_f72_tenant_id ON rj_gamma_redaction_entities_f72 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_sanitized_clones_f72 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	source_deck_id VARCHAR(128) NOT NULL, 
	source_client_name VARCHAR(160) NOT NULL, 
	replacement_alias VARCHAR(160) NOT NULL, 
	sanitized_text VARCHAR NOT NULL, 
	entity_redaction_count INTEGER NOT NULL, 
	zero_leak_verified BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f72_clone_tenant_idem ON rj_gamma_sanitized_clones_f72 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f72_clone_tenant_status ON rj_gamma_sanitized_clones_f72 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_sanitized_clones_f72_tenant_id ON rj_gamma_sanitized_clones_f72 (tenant_id);
