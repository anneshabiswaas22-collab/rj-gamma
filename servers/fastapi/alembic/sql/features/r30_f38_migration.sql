-- Idempotent SQL DDL migration for R30-F38 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_standalone_web_shell_f38 (
	id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	workspace_name VARCHAR(256) NOT NULL, 
	active_route VARCHAR(128) NOT NULL, 
	dtcg_theme_version VARCHAR(32) NOT NULL, 
	onboarding_completed_pct FLOAT NOT NULL, 
	wcag_aa_verified BOOLEAN NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	updated_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f38_tenant_idem ON rj_gamma_standalone_web_shell_f38 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_r30_f38_tenant_status ON rj_gamma_standalone_web_shell_f38 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_standalone_web_shell_f38_idempotency_key ON rj_gamma_standalone_web_shell_f38 (idempotency_key);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_standalone_web_shell_f38_status ON rj_gamma_standalone_web_shell_f38 (status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_standalone_web_shell_f38_tenant_id ON rj_gamma_standalone_web_shell_f38 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_web_onboarding_steps_f38 (
	id VARCHAR(128) NOT NULL, 
	shell_id VARCHAR(128) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	step_key VARCHAR(64) NOT NULL, 
	completed BOOLEAN NOT NULL, 
	created_at VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_r30_f38_step_tenant_shell ON rj_gamma_web_onboarding_steps_f38 (tenant_id, shell_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_web_onboarding_steps_f38_shell_id ON rj_gamma_web_onboarding_steps_f38 (shell_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_web_onboarding_steps_f38_tenant_id ON rj_gamma_web_onboarding_steps_f38 (tenant_id);
