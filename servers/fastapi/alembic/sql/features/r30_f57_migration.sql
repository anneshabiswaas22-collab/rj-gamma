-- Idempotent SQL DDL migration for R30-F57 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_synced_vault_slides_f57 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	vault_key VARCHAR(128) NOT NULL, 
	title VARCHAR(160) NOT NULL, 
	legal_footer_text VARCHAR(1024) NOT NULL, 
	legal_locked BOOLEAN NOT NULL, 
	linked_decks_count INTEGER NOT NULL, 
	content_sha256 VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f57_vault_tenant_idem ON rj_gamma_synced_vault_slides_f57 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f57_vault_tenant_status ON rj_gamma_synced_vault_slides_f57 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_synced_vault_slides_f57_tenant_id ON rj_gamma_synced_vault_slides_f57 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_vault_push_propagations_f57 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	vault_slide_id VARCHAR(64) NOT NULL, 
	target_deck_id VARCHAR(64) NOT NULL, 
	synced_version INTEGER NOT NULL, 
	propagation_status VARCHAR(32) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f57_propagation_tenant_slide ON rj_gamma_vault_push_propagations_f57 (tenant_id, vault_slide_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_vault_push_propagations_f57_tenant_id ON rj_gamma_vault_push_propagations_f57 (tenant_id);
