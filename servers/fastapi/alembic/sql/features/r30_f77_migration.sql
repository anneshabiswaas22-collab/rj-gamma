-- Idempotent SQL DDL migration for R30-F77 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_mcp_patch_sessions_f77 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	deck_id VARCHAR(128) NOT NULL, 
	transport_mode VARCHAR(16) NOT NULL, 
	oauth_scope VARCHAR(256) NOT NULL, 
	agent_client_id VARCHAR(128) NOT NULL, 
	patch_ops_count INTEGER NOT NULL, 
	latency_ms FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	patch_digest_sha256 VARCHAR(64) NOT NULL, 
	signature_hmac VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	version INTEGER NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f77_session_tenant_deck ON rj_gamma_mcp_patch_sessions_f77 (tenant_id, deck_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f77_session_tenant_idem ON rj_gamma_mcp_patch_sessions_f77 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f77_session_tenant_status ON rj_gamma_mcp_patch_sessions_f77 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_mcp_patch_sessions_f77_tenant_id ON rj_gamma_mcp_patch_sessions_f77 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_mcp_slide_snapshots_f77 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	snapshot_sha256 VARCHAR(64) NOT NULL, 
	is_undo_checkpoint BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f77_snapshot_tenant_session ON rj_gamma_mcp_slide_snapshots_f77 (tenant_id, session_id);

CREATE INDEX IF NOT EXISTS ix_f77_snapshot_tenant_slide ON rj_gamma_mcp_slide_snapshots_f77 (tenant_id, session_id, slide_index);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_mcp_slide_snapshots_f77_session_id ON rj_gamma_mcp_slide_snapshots_f77 (session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_mcp_slide_snapshots_f77_tenant_id ON rj_gamma_mcp_slide_snapshots_f77 (tenant_id);
