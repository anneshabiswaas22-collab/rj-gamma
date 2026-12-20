-- Idempotent SQL DDL migration for R30-F39 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_desktop_device_sync_f39 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	platform_os VARCHAR(32) NOT NULL, 
	app_version VARCHAR(64) NOT NULL, 
	airgapped_mode BOOLEAN NOT NULL, 
	delta_cursor INTEGER NOT NULL, 
	keychain_bound BOOLEAN NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f39_tenant_idem ON rj_gamma_desktop_device_sync_f39 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f39_tenant_status ON rj_gamma_desktop_device_sync_f39 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_desktop_device_sync_f39_idempotency_key ON rj_gamma_desktop_device_sync_f39 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_desktop_device_sync_f39_status ON rj_gamma_desktop_device_sync_f39 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_desktop_device_sync_f39_tenant_id ON rj_gamma_desktop_device_sync_f39 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_desktop_watcher_events_f39 (
	id VARCHAR(128) NOT NULL, 
	device_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	file_hash_sha256 VARCHAR(64) NOT NULL, 
	event_kind VARCHAR(32) NOT NULL, 
	reconciled BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f39_watcher_tenant_device ON rj_gamma_desktop_watcher_events_f39 (tenant_id, device_id);

CREATE INDEX IF NOT EXISTS ix_r30_f39_watcher_tenant_hash ON rj_gamma_desktop_watcher_events_f39 (tenant_id, file_hash_sha256);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_desktop_watcher_events_f39_device_id ON rj_gamma_desktop_watcher_events_f39 (device_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_desktop_watcher_events_f39_tenant_id ON rj_gamma_desktop_watcher_events_f39 (tenant_id);
