-- Idempotent SQL DDL migration for R30-F67 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_audience_polls_f67 (
	id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	question VARCHAR(300) NOT NULL, 
	options_json VARCHAR NOT NULL, 
	vote_counts_json VARCHAR NOT NULL, 
	is_open BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f67_poll_tenant_session ON rj_gamma_audience_polls_f67 (tenant_id, session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_audience_polls_f67_session_id ON rj_gamma_audience_polls_f67 (session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_audience_polls_f67_tenant_id ON rj_gamma_audience_polls_f67 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_presenter_sessions_f67 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	current_slide_index INTEGER NOT NULL, 
	total_slides INTEGER NOT NULL, 
	qr_join_code VARCHAR(32) NOT NULL, 
	remote_pairing_hmac VARCHAR(64) NOT NULL, 
	anon_voting_enabled BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f67_presenter_tenant_idem ON rj_gamma_presenter_sessions_f67 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f67_presenter_tenant_status ON rj_gamma_presenter_sessions_f67 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_presenter_sessions_f67_tenant_id ON rj_gamma_presenter_sessions_f67 (tenant_id);
