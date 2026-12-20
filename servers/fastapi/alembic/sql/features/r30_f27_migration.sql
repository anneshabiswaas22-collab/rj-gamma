-- Idempotent SQL DDL migration for R30-F27 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_enterprise_audit_chain_f27 (
	id VARCHAR(64) NOT NULL, 
	sync_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	seq_no INTEGER NOT NULL, 
	action VARCHAR(64) NOT NULL, 
	actor_id VARCHAR(128) NOT NULL, 
	previous_hash VARCHAR(64) NOT NULL, 
	entry_hash VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_f27_audit_sync_seq UNIQUE (sync_id, seq_no)
);

CREATE INDEX IF NOT EXISTS ix_f27_audit_tenant_sync ON rj_gamma_enterprise_audit_chain_f27 (tenant_id, sync_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_enterprise_audit_chain_f27_sync_id ON rj_gamma_enterprise_audit_chain_f27 (sync_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_enterprise_audit_chain_f27_tenant_id ON rj_gamma_enterprise_audit_chain_f27 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_enterprise_scim_sync_f27 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	idp_protocol VARCHAR(16) NOT NULL, 
	idp_issuer VARCHAR(512) NOT NULL, 
	scim_group VARCHAR(256) NOT NULL, 
	rebac_relation VARCHAR(128) NOT NULL, 
	tuples_json VARCHAR NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_f27_tenant_idem UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f27_sync_tenant_status ON rj_gamma_enterprise_scim_sync_f27 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_enterprise_scim_sync_f27_tenant_id ON rj_gamma_enterprise_scim_sync_f27 (tenant_id);
