-- Idempotent SQL DDL migration for R30-F76 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_offline_crdt_merges_f76 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	conflict_strategy VARCHAR(32) NOT NULL, 
	merged_hash_sha256 VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(session_id) REFERENCES rj_gamma_offline_studio_sessions_f76 (id)
);

CREATE INDEX IF NOT EXISTS ix_f76_merge_tenant_session ON rj_gamma_offline_crdt_merges_f76 (tenant_id, session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_offline_crdt_merges_f76_session_id ON rj_gamma_offline_crdt_merges_f76 (session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_offline_crdt_merges_f76_tenant_id ON rj_gamma_offline_crdt_merges_f76 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_offline_studio_sessions_f76 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	device_id VARCHAR(128) NOT NULL, 
	tauri_app_version VARCHAR(32) NOT NULL, 
	local_ollama_model VARCHAR(128), 
	offline_pptx_sha256 VARCHAR(64) NOT NULL, 
	crdt_vector_clock_json VARCHAR NOT NULL, 
	sync_state VARCHAR(32) NOT NULL, 
	signature_hmac VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	version INTEGER NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f76_session_tenant_deck ON rj_gamma_offline_studio_sessions_f76 (tenant_id, deck_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f76_session_tenant_idem ON rj_gamma_offline_studio_sessions_f76 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f76_session_tenant_sync ON rj_gamma_offline_studio_sessions_f76 (tenant_id, sync_state);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_offline_studio_sessions_f76_deck_id ON rj_gamma_offline_studio_sessions_f76 (deck_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_offline_studio_sessions_f76_tenant_id ON rj_gamma_offline_studio_sessions_f76 (tenant_id);
