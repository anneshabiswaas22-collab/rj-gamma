-- Idempotent SQL DDL migration for R30-F34 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_mobile_mutations_f34 (
	id VARCHAR(128) NOT NULL, 
	cursor_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	client_seq INTEGER NOT NULL, 
	entity_ref VARCHAR(256) NOT NULL, 
	op_type VARCHAR(32) NOT NULL, 
	replayed BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f34_mut_tenant_cursor ON rj_gamma_mobile_mutations_f34 (tenant_id, cursor_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_mobile_mutations_f34_cursor_id ON rj_gamma_mobile_mutations_f34 (cursor_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_mobile_mutations_f34_tenant_id ON rj_gamma_mobile_mutations_f34 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_mobile_sync_cursors_f34 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	device_id VARCHAR(128) NOT NULL, 
	cursor_seq INTEGER NOT NULL, 
	push_endpoint_hash VARCHAR(64) NOT NULL, 
	pwa_score INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f34_tenant_idem ON rj_gamma_mobile_sync_cursors_f34 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f34_tenant_status ON rj_gamma_mobile_sync_cursors_f34 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_mobile_sync_cursors_f34_idempotency_key ON rj_gamma_mobile_sync_cursors_f34 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_mobile_sync_cursors_f34_status ON rj_gamma_mobile_sync_cursors_f34 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_mobile_sync_cursors_f34_tenant_id ON rj_gamma_mobile_sync_cursors_f34 (tenant_id);
