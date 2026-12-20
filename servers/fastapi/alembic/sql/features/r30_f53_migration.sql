-- Idempotent SQL DDL migration for R30-F53 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_crm_deal_decks_f53 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deal_id VARCHAR(64) NOT NULL, 
	account_name VARCHAR(160) NOT NULL, 
	r10_call_summary_id VARCHAR(64) NOT NULL, 
	crm_data_sparse BOOLEAN NOT NULL, 
	clarifying_questions_json VARCHAR NOT NULL, 
	generation_latency_sec FLOAT NOT NULL, 
	rebac_deal_perm_verified BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f53_deal_tenant_idem ON rj_gamma_crm_deal_decks_f53 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f53_deal_tenant_status ON rj_gamma_crm_deal_decks_f53 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crm_deal_decks_f53_tenant_id ON rj_gamma_crm_deal_decks_f53 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_crm_deck_sync_events_f53 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	deck_record_id VARCHAR(64) NOT NULL, 
	direction VARCHAR(32) NOT NULL, 
	synced_fields_json VARCHAR NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f53_sync_tenant_deck ON rj_gamma_crm_deck_sync_events_f53 (tenant_id, deck_record_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crm_deck_sync_events_f53_tenant_id ON rj_gamma_crm_deck_sync_events_f53 (tenant_id);
