-- Idempotent SQL DDL migration for R30-F42 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_chart_refresh_snapshots_f42 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	binding_id VARCHAR(128) NOT NULL, 
	chart_count INTEGER NOT NULL, 
	duration_ms FLOAT NOT NULL, 
	used_cached_fallback BOOLEAN NOT NULL, 
	snapshot_sha256 VARCHAR(64) NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f42_snap_tenant_binding ON rj_gamma_chart_refresh_snapshots_f42 (tenant_id, binding_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_chart_refresh_snapshots_f42_binding_id ON rj_gamma_chart_refresh_snapshots_f42 (binding_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_chart_refresh_snapshots_f42_tenant_id ON rj_gamma_chart_refresh_snapshots_f42 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_live_chart_bindings_f42 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	chart_title VARCHAR(256) NOT NULL, 
	sql_query VARCHAR(4096) NOT NULL, 
	chart_engine VARCHAR(32) NOT NULL, 
	acl_policy_id VARCHAR(128) NOT NULL, 
	refresh_sla_ms INTEGER NOT NULL, 
	last_refresh_ms FLOAT NOT NULL, 
	cached_snapshot_tag VARCHAR(64), 
	takeaway_callout VARCHAR(1024) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f42_tenant_idem ON rj_gamma_live_chart_bindings_f42 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f42_tenant_status ON rj_gamma_live_chart_bindings_f42 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_live_chart_bindings_f42_idempotency_key ON rj_gamma_live_chart_bindings_f42 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_live_chart_bindings_f42_status ON rj_gamma_live_chart_bindings_f42 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_live_chart_bindings_f42_tenant_id ON rj_gamma_live_chart_bindings_f42 (tenant_id);
