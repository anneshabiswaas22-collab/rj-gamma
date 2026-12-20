-- Idempotent SQL DDL migration for R30-F44 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_crdt_canvas_pins_f44 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	doc_id VARCHAR(128) NOT NULL, 
	x_pos FLOAT NOT NULL, 
	y_pos FLOAT NOT NULL, 
	comment_text VARCHAR(2000) NOT NULL, 
	resolved BOOLEAN NOT NULL, 
	author_id VARCHAR(128) NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f44_pin_tenant_doc ON rj_gamma_crdt_canvas_pins_f44 (tenant_id, doc_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crdt_canvas_pins_f44_doc_id ON rj_gamma_crdt_canvas_pins_f44 (doc_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crdt_canvas_pins_f44_tenant_id ON rj_gamma_crdt_canvas_pins_f44 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_crdt_slide_docs_f44 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(128) NOT NULL, 
	slide_id VARCHAR(128) NOT NULL, 
	vector_clock_json VARCHAR NOT NULL, 
	crdt_state_json VARCHAR NOT NULL, 
	sync_p95_ms FLOAT NOT NULL, 
	slide_acl_scope VARCHAR(128) NOT NULL, 
	per_slide_split BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f44_tenant_idem ON rj_gamma_crdt_slide_docs_f44 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f44_tenant_status ON rj_gamma_crdt_slide_docs_f44 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crdt_slide_docs_f44_deck_id ON rj_gamma_crdt_slide_docs_f44 (deck_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crdt_slide_docs_f44_idempotency_key ON rj_gamma_crdt_slide_docs_f44 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crdt_slide_docs_f44_slide_id ON rj_gamma_crdt_slide_docs_f44 (slide_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crdt_slide_docs_f44_status ON rj_gamma_crdt_slide_docs_f44 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_crdt_slide_docs_f44_tenant_id ON rj_gamma_crdt_slide_docs_f44 (tenant_id);
