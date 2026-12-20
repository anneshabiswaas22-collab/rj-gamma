-- Idempotent SQL DDL migration for R30-F68 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_e2ee_board_vaults_f68 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	vault_name VARCHAR(200) NOT NULL, 
	mls_group_id VARCHAR(128) NOT NULL, 
	mls_epoch INTEGER NOT NULL, 
	cipher_suite VARCHAR(64) NOT NULL, 
	zdr_enforced BOOLEAN NOT NULL, 
	ciphertext_sha256 VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f68_vault_tenant_idem ON rj_gamma_e2ee_board_vaults_f68 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f68_vault_tenant_status ON rj_gamma_e2ee_board_vaults_f68 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_e2ee_board_vaults_f68_tenant_id ON rj_gamma_e2ee_board_vaults_f68 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_e2ee_mls_envelopes_f68 (
	id VARCHAR(64) NOT NULL, 
	vault_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	epoch INTEGER NOT NULL, 
	nonce_hex VARCHAR(24) NOT NULL, 
	auth_tag_hex VARCHAR(32) NOT NULL, 
	ciphertext_b64 VARCHAR NOT NULL, 
	envelope_sha256 VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f68_env_tenant_epoch ON rj_gamma_e2ee_mls_envelopes_f68 (tenant_id, vault_id, epoch);

CREATE INDEX IF NOT EXISTS ix_f68_env_tenant_vault ON rj_gamma_e2ee_mls_envelopes_f68 (tenant_id, vault_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_e2ee_mls_envelopes_f68_tenant_id ON rj_gamma_e2ee_mls_envelopes_f68 (tenant_id);
