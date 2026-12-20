-- Idempotent SQL DDL migration for R30-F26 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_comms_delivery_log_f26 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	sender_domain VARCHAR(255) NOT NULL, 
	recipient_email VARCHAR(320) NOT NULL, 
	subject VARCHAR(512) NOT NULL, 
	dkim_signature VARCHAR(256) NOT NULL, 
	mta_sts_mode VARCHAR(32) NOT NULL, 
	reply_to_token VARCHAR(256) NOT NULL, 
	payload_json VARCHAR NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_f26_tenant_idem UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f26_tenant_status ON rj_gamma_comms_delivery_log_f26 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_comms_delivery_log_f26_tenant_id ON rj_gamma_comms_delivery_log_f26 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_comms_reply_events_f26 (
	id VARCHAR(64) NOT NULL, 
	delivery_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	sender_email VARCHAR(320) NOT NULL, 
	body_hash VARCHAR(64) NOT NULL, 
	dkim_verified BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f26_reply_tenant_delivery ON rj_gamma_comms_reply_events_f26 (tenant_id, delivery_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_comms_reply_events_f26_tenant_id ON rj_gamma_comms_reply_events_f26 (tenant_id);
