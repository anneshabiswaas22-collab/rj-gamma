-- Idempotent SQL DDL migration for R30-F29 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_audio_chunks_f29 (
	id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	chunk_index INTEGER NOT NULL, 
	vad_speech_detected BOOLEAN NOT NULL, 
	byte_length INTEGER NOT NULL, 
	chunk_sha256 VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(session_id) REFERENCES rj_gamma_audio_media_sessions_f29 (id)
);

CREATE INDEX IF NOT EXISTS ix_f29_chunk_tenant_session ON rj_gamma_audio_chunks_f29 (tenant_id, session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_audio_chunks_f29_session_id ON rj_gamma_audio_chunks_f29 (session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_audio_chunks_f29_tenant_id ON rj_gamma_audio_chunks_f29 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_audio_media_sessions_f29 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	locale VARCHAR(16) NOT NULL, 
	voice_id VARCHAR(64) NOT NULL, 
	script_text VARCHAR NOT NULL, 
	vad_threshold FLOAT NOT NULL, 
	duration_ms INTEGER NOT NULL, 
	audio_sha256 VARCHAR(64) NOT NULL, 
	payload_json VARCHAR NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_f29_tenant_idem UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f29_tenant_status ON rj_gamma_audio_media_sessions_f29 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_audio_media_sessions_f29_tenant_id ON rj_gamma_audio_media_sessions_f29 (tenant_id);
