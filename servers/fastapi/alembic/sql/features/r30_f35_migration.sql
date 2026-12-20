-- Idempotent SQL DDL migration for R30-F35 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_autonomous_agent_runs_f35 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	goal VARCHAR(1024) NOT NULL, 
	model_profile VARCHAR(64) NOT NULL, 
	max_steps INTEGER NOT NULL, 
	steps_executed INTEGER NOT NULL, 
	spinup_ms FLOAT NOT NULL, 
	plan_json VARCHAR NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f35_tenant_idem ON rj_gamma_autonomous_agent_runs_f35 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f35_tenant_status ON rj_gamma_autonomous_agent_runs_f35 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_autonomous_agent_runs_f35_idempotency_key ON rj_gamma_autonomous_agent_runs_f35 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_autonomous_agent_runs_f35_status ON rj_gamma_autonomous_agent_runs_f35 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_autonomous_agent_runs_f35_tenant_id ON rj_gamma_autonomous_agent_runs_f35 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_autonomous_agent_steps_f35 (
	id VARCHAR(128) NOT NULL, 
	run_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	step_index INTEGER NOT NULL, 
	node_id VARCHAR(64) NOT NULL, 
	phase VARCHAR(32) NOT NULL, 
	action_summary VARCHAR(512) NOT NULL, 
	reward_score FLOAT NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f35_step_tenant_run ON rj_gamma_autonomous_agent_steps_f35 (tenant_id, run_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_autonomous_agent_steps_f35_run_id ON rj_gamma_autonomous_agent_steps_f35 (run_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_autonomous_agent_steps_f35_tenant_id ON rj_gamma_autonomous_agent_steps_f35 (tenant_id);
