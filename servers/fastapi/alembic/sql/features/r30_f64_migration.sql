-- Idempotent SQL DDL migration for R30-F64 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_brand_visual_jobs_f64 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	deck_id VARCHAR(64) NOT NULL, 
	slide_index INTEGER NOT NULL, 
	brand_kit_id VARCHAR(64) NOT NULL, 
	palette_hex_json VARCHAR NOT NULL, 
	style_lora_ref VARCHAR(256) NOT NULL, 
	art_director_prompt VARCHAR NOT NULL, 
	aspect_ratio VARCHAR(16) NOT NULL, 
	dependency_graph_json VARCHAR NOT NULL, 
	provenance_hmac VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	created_by VARCHAR(128) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f64_visual_job_tenant_deck ON rj_gamma_brand_visual_jobs_f64 (tenant_id, deck_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_f64_visual_job_tenant_idem ON rj_gamma_brand_visual_jobs_f64 (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS ix_f64_visual_job_tenant_status ON rj_gamma_brand_visual_jobs_f64 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_brand_visual_jobs_f64_tenant_id ON rj_gamma_brand_visual_jobs_f64 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_c2pa_visual_assets_f64 (
	id VARCHAR(64) NOT NULL, 
	visual_job_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(64) NOT NULL, 
	asset_format VARCHAR(16) NOT NULL, 
	c2pa_manifest_sha256 VARCHAR(64) NOT NULL, 
	palette_compliance_score FLOAT NOT NULL, 
	preview_svg VARCHAR NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f64_asset_tenant_job ON rj_gamma_c2pa_visual_assets_f64 (tenant_id, visual_job_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_c2pa_visual_assets_f64_tenant_id ON rj_gamma_c2pa_visual_assets_f64 (tenant_id);
