-- Idempotent SQL DDL migration for R30-F41 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_slide_master_slot_audit_f41 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	master_id VARCHAR(128) NOT NULL, 
	slot_name VARCHAR(128) NOT NULL, 
	action VARCHAR(64) NOT NULL, 
	intact BOOLEAN NOT NULL, 
	fallback_used BOOLEAN NOT NULL, 
	detail_json VARCHAR NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f41_audit_tenant_master ON rj_gamma_slide_master_slot_audit_f41 (tenant_id, master_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_master_slot_audit_f41_master_id ON rj_gamma_slide_master_slot_audit_f41 (master_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_master_slot_audit_f41_tenant_id ON rj_gamma_slide_master_slot_audit_f41 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_slide_master_vault_f41 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	template_name VARCHAR(256) NOT NULL, 
	file_format VARCHAR(16) NOT NULL, 
	master_xml_sha256 VARCHAR(64) NOT NULL, 
	locked_slots_json VARCHAR NOT NULL, 
	exotic_xml_fallback BOOLEAN NOT NULL, 
	master_intact_pct FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f41_vault_tenant_idem ON rj_gamma_slide_master_vault_f41 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f41_vault_tenant_status ON rj_gamma_slide_master_vault_f41 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_master_vault_f41_idempotency_key ON rj_gamma_slide_master_vault_f41 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_master_vault_f41_status ON rj_gamma_slide_master_vault_f41 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_slide_master_vault_f41_tenant_id ON rj_gamma_slide_master_vault_f41 (tenant_id);
