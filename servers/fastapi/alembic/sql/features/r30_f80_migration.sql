-- Idempotent SQL DDL migration for R30-F80 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_nl_execution_plans_f80 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	prompt_summary VARCHAR(240) NOT NULL, 
	risk_tier VARCHAR(32) NOT NULL, 
	hitl_approved BOOLEAN NOT NULL, 
	step_count INTEGER NOT NULL, 
	encrypted_context_b64 VARCHAR(4096) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f80_plan_tenant_idem ON rj_gamma_nl_execution_plans_f80 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f80_plan_tenant_status ON rj_gamma_nl_execution_plans_f80 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_nl_execution_plans_f80_tenant_id ON rj_gamma_nl_execution_plans_f80 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_nl_execution_steps_f80 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	plan_id VARCHAR(64) NOT NULL, 
	step_index INTEGER NOT NULL, 
	action_type VARCHAR(64) NOT NULL, 
	target_resource VARCHAR(160) NOT NULL, 
	step_status VARCHAR(32) NOT NULL, 
	step_hmac VARCHAR(64) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f80_step_tenant_plan ON rj_gamma_nl_execution_steps_f80 (tenant_id, plan_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_nl_execution_steps_f80_tenant_id ON rj_gamma_nl_execution_steps_f80 (tenant_id);
