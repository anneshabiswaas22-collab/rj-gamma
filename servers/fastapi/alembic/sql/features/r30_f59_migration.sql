-- Idempotent SQL DDL migration for R30-F59 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_adversarial_qa_items_f59 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	question_text VARCHAR(512) NOT NULL, 
	suggested_answer VARCHAR(1024) NOT NULL, 
	difficulty VARCHAR(24) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f59_qa_item_tenant_session ON rj_gamma_adversarial_qa_items_f59 (tenant_id, session_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_adversarial_qa_items_f59_tenant_id ON rj_gamma_adversarial_qa_items_f59 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_rehearsal_sessions_f59 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	target_wpm INTEGER NOT NULL, 
	total_words INTEGER NOT NULL, 
	estimated_duration_min FLOAT NOT NULL, 
	adversarial_qa_count INTEGER NOT NULL, 
	private_presenter_view BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f59_rehearsal_tenant_idem ON rj_gamma_rehearsal_sessions_f59 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f59_rehearsal_tenant_status ON rj_gamma_rehearsal_sessions_f59 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_rehearsal_sessions_f59_tenant_id ON rj_gamma_rehearsal_sessions_f59 (tenant_id);
