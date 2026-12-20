-- Idempotent SQL DDL migration for R30-F36 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_regional_shard_directory_f36 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	home_region VARCHAR(32) NOT NULL, 
	replica_regions_json VARCHAR NOT NULL, 
	routing_mode VARCHAR(32) NOT NULL, 
	ttfb_ms FLOAT NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f36_tenant_idem ON rj_gamma_regional_shard_directory_f36 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f36_tenant_status ON rj_gamma_regional_shard_directory_f36 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_regional_shard_directory_f36_home_region ON rj_gamma_regional_shard_directory_f36 (home_region);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_regional_shard_directory_f36_idempotency_key ON rj_gamma_regional_shard_directory_f36 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_regional_shard_directory_f36_status ON rj_gamma_regional_shard_directory_f36 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_regional_shard_directory_f36_tenant_id ON rj_gamma_regional_shard_directory_f36 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_replication_lag_events_f36 (
	id VARCHAR(128) NOT NULL, 
	shard_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	target_region VARCHAR(32) NOT NULL, 
	lag_ms FLOAT NOT NULL, 
	healthy BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f36_lag_tenant_shard ON rj_gamma_replication_lag_events_f36 (tenant_id, shard_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_replication_lag_events_f36_shard_id ON rj_gamma_replication_lag_events_f36 (shard_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_replication_lag_events_f36_tenant_id ON rj_gamma_replication_lag_events_f36 (tenant_id);
