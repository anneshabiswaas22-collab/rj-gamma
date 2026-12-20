-- Idempotent SQL DDL migration for R30-F37 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_ecosystem_federation_links_f37 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	partner_org_id VARCHAR(128) NOT NULL, 
	shared_capabilities_json VARCHAR NOT NULL, 
	handshake_ms FLOAT NOT NULL, 
	negotiated_token_hash VARCHAR(64) NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f37_tenant_idem ON rj_gamma_ecosystem_federation_links_f37 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f37_tenant_status ON rj_gamma_ecosystem_federation_links_f37 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ecosystem_federation_links_f37_idempotency_key ON rj_gamma_ecosystem_federation_links_f37 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ecosystem_federation_links_f37_partner_org_id ON rj_gamma_ecosystem_federation_links_f37 (partner_org_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ecosystem_federation_links_f37_status ON rj_gamma_ecosystem_federation_links_f37 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_ecosystem_federation_links_f37_tenant_id ON rj_gamma_ecosystem_federation_links_f37 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_federation_listings_f37 (
	id VARCHAR(128) NOT NULL, 
	link_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	asset_slug VARCHAR(128) NOT NULL, 
	license_tier VARCHAR(32) NOT NULL, 
	active BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f37_listing_tenant_link ON rj_gamma_federation_listings_f37 (tenant_id, link_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_federation_listings_f37_link_id ON rj_gamma_federation_listings_f37 (link_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_federation_listings_f37_tenant_id ON rj_gamma_federation_listings_f37 (tenant_id);
