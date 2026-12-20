-- Idempotent SQL DDL migration for R30-F62 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_external_sync_links_f62 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	provider VARCHAR(32) NOT NULL, 
	external_file_id VARCHAR(256) NOT NULL, 
	sync_direction VARCHAR(32) NOT NULL, 
	oauth_scope_csv VARCHAR(1024) NOT NULL, 
	token_fingerprint_sha256 VARCHAR(64) NOT NULL, 
	conflict_strategy VARCHAR(32) NOT NULL, 
	dependency_graph_json VARCHAR NOT NULL, 
	sync_signature_hmac VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f62_sync_tenant_idem ON rj_gamma_external_sync_links_f62 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f62_sync_tenant_provider ON rj_gamma_external_sync_links_f62 (tenant_id, provider);

CREATE INDEX IF NOT EXISTS ix_f62_sync_tenant_status ON rj_gamma_external_sync_links_f62 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_external_sync_links_f62_tenant_id ON rj_gamma_external_sync_links_f62 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_external_sync_revisions_f62 (
	id VARCHAR(64) NOT NULL, 
	sync_link_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	direction VARCHAR(32) NOT NULL, 
	slides_changed_count INTEGER NOT NULL, 
	diff_summary_json VARCHAR NOT NULL, 
	payload_sha256 VARCHAR(64) NOT NULL, 
	synced_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f62_rev_tenant_link ON rj_gamma_external_sync_revisions_f62 (tenant_id, sync_link_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_external_sync_revisions_f62_tenant_id ON rj_gamma_external_sync_revisions_f62 (tenant_id);
