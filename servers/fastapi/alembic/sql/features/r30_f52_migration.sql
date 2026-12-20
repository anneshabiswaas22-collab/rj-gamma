-- Idempotent SQL DDL migration for R30-F52 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_remotion_scene_tracks_f52 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	job_id VARCHAR(64) NOT NULL, 
	scene_index INTEGER NOT NULL, 
	narration_text VARCHAR NOT NULL, 
	start_ms INTEGER NOT NULL, 
	end_ms INTEGER NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f52_scene_tenant_job ON rj_gamma_remotion_scene_tracks_f52 (tenant_id, job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_remotion_scene_tracks_f52_tenant_id ON rj_gamma_remotion_scene_tracks_f52 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_remotion_video_jobs_f52 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_count INTEGER NOT NULL, 
	voice_id VARCHAR(64) NOT NULL, 
	voice_consent_verified BOOLEAN NOT NULL, 
	pacing_pass_enabled BOOLEAN NOT NULL, 
	word_timestamp_sync BOOLEAN NOT NULL, 
	render_duration_sec FLOAT NOT NULL, 
	video_manifest_sha256 VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f52_video_tenant_idem ON rj_gamma_remotion_video_jobs_f52 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f52_video_tenant_status ON rj_gamma_remotion_video_jobs_f52 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_remotion_video_jobs_f52_tenant_id ON rj_gamma_remotion_video_jobs_f52 (tenant_id);
