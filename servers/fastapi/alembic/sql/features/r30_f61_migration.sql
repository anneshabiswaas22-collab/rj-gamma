-- Idempotent SQL DDL migration for R30-F61 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_airgap_egress_audits_f61 (
	id VARCHAR(64) NOT NULL, 
	deployment_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	probe_target VARCHAR(256) NOT NULL, 
	blocked_egress_count INTEGER NOT NULL, 
	compliance_status VARCHAR(32) NOT NULL, 
	evidence_sha256 VARCHAR(64) NOT NULL, 
	audited_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f61_audit_tenant_deploy ON rj_gamma_airgap_egress_audits_f61 (tenant_id, deployment_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_airgap_egress_audits_f61_tenant_id ON rj_gamma_airgap_egress_audits_f61 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_sovereign_deployments_f61 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	deployment_name VARCHAR(128) NOT NULL, 
	runtime_engine VARCHAR(32) NOT NULL, 
	model_digest_sha256 VARCHAR(64) NOT NULL, 
	storage_backend VARCHAR(32) NOT NULL, 
	airgap_egress_policy VARCHAR(32) NOT NULL, 
	helm_chart_version VARCHAR(32) NOT NULL, 
	dependency_graph_json VARCHAR NOT NULL, 
	manifest_yaml VARCHAR NOT NULL, 
	attestation_hmac VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f61_deploy_tenant_idem ON rj_gamma_sovereign_deployments_f61 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f61_deploy_tenant_status ON rj_gamma_sovereign_deployments_f61 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_sovereign_deployments_f61_tenant_id ON rj_gamma_sovereign_deployments_f61 (tenant_id);
