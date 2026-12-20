-- Idempotent SQL DDL migration for R30-F79 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_model_license_audits_f79 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	route_id VARCHAR(64) NOT NULL, 
	license_spdx VARCHAR(64) NOT NULL, 
	decision VARCHAR(32) NOT NULL, 
	audit_sha256 VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f79_audit_tenant_route ON rj_gamma_model_license_audits_f79 (tenant_id, route_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_model_license_audits_f79_route_id ON rj_gamma_model_license_audits_f79 (route_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_model_license_audits_f79_tenant_id ON rj_gamma_model_license_audits_f79 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_open_weight_routes_f79 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	route_name VARCHAR(160) NOT NULL, 
	model_id VARCHAR(160) NOT NULL, 
	license_spdx VARCHAR(64) NOT NULL, 
	endpoint_url VARCHAR(512) NOT NULL, 
	max_vram_gb FLOAT NOT NULL, 
	cost_per_1m_tokens_usd FLOAT NOT NULL, 
	commercial_safe BOOLEAN NOT NULL, 
	routing_score FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	policy_sha256 VARCHAR(64) NOT NULL, 
	signature_hmac VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	version INTEGER NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f79_route_tenant_idem ON rj_gamma_open_weight_routes_f79 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f79_route_tenant_status ON rj_gamma_open_weight_routes_f79 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_open_weight_routes_f79_tenant_id ON rj_gamma_open_weight_routes_f79 (tenant_id);
