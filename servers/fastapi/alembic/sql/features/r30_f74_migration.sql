-- Idempotent SQL DDL migration for R30-F74 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_cobrand_restyles_f74 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(128) NOT NULL, 
	prospect_name VARCHAR(160) NOT NULL, 
	theme_mode VARCHAR(16) NOT NULL, 
	prospect_accent_hex VARCHAR(7) NOT NULL, 
	prospect_logo_url VARCHAR(512), 
	master_lock_respected BOOLEAN NOT NULL, 
	swap_count INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f74_restyle_tenant_deck ON rj_gamma_cobrand_restyles_f74 (tenant_id, deck_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f74_restyle_tenant_idem ON rj_gamma_cobrand_restyles_f74 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f74_restyle_tenant_status ON rj_gamma_cobrand_restyles_f74 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_cobrand_restyles_f74_tenant_id ON rj_gamma_cobrand_restyles_f74 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_semantic_token_swaps_f74 (
	id VARCHAR(64) NOT NULL, 
	restyle_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	token_name VARCHAR(128) NOT NULL, 
	previous_value VARCHAR(256) NOT NULL, 
	swapped_value VARCHAR(256) NOT NULL, 
	locked_preserved BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f74_swap_tenant_restyle ON rj_gamma_semantic_token_swaps_f74 (tenant_id, restyle_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_semantic_token_swaps_f74_tenant_id ON rj_gamma_semantic_token_swaps_f74 (tenant_id);
