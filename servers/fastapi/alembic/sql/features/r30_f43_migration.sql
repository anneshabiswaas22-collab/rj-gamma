-- Idempotent SQL DDL migration for R30-F43 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_evidence_citations_f43 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	deck_id VARCHAR(128) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	claim_text VARCHAR(4000) NOT NULL, 
	source_chunk_id VARCHAR(128), 
	footnote_label VARCHAR(256) NOT NULL, 
	verify_badge_required BOOLEAN NOT NULL, 
	ungrounded_ratio FLOAT NOT NULL, 
	external_leak_blocked BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f43_tenant_idem ON rj_gamma_evidence_citations_f43 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f43_tenant_status ON rj_gamma_evidence_citations_f43 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_evidence_citations_f43_deck_id ON rj_gamma_evidence_citations_f43 (deck_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_evidence_citations_f43_idempotency_key ON rj_gamma_evidence_citations_f43 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_evidence_citations_f43_status ON rj_gamma_evidence_citations_f43 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_evidence_citations_f43_tenant_id ON rj_gamma_evidence_citations_f43 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_fact_guard_verdicts_f43 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	citation_id VARCHAR(128) NOT NULL, 
	grounded BOOLEAN NOT NULL, 
	badge VARCHAR(32) NOT NULL, 
	confidence FLOAT NOT NULL, 
	detail_json VARCHAR NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f43_vrd_tenant_cit ON rj_gamma_fact_guard_verdicts_f43 (tenant_id, citation_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_fact_guard_verdicts_f43_citation_id ON rj_gamma_fact_guard_verdicts_f43 (citation_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_fact_guard_verdicts_f43_tenant_id ON rj_gamma_fact_guard_verdicts_f43 (tenant_id);
