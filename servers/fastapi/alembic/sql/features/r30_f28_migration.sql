-- Idempotent SQL DDL migration for R30-F28 (isolated 1-feature PR)

CREATE TABLE IF NOT EXISTS rj_gamma_graph_edges_f28 (
	id VARCHAR(64) NOT NULL, 
	graph_id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	source_entity VARCHAR(128) NOT NULL, 
	target_entity VARCHAR(128) NOT NULL, 
	relation_type VARCHAR(64) NOT NULL, 
	weight FLOAT NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_f28_edge_tenant_graph ON rj_gamma_graph_edges_f28 (tenant_id, graph_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_graph_edges_f28_graph_id ON rj_gamma_graph_edges_f28 (graph_id);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_graph_edges_f28_tenant_id ON rj_gamma_graph_edges_f28 (tenant_id);

CREATE TABLE IF NOT EXISTS rj_gamma_graph_sync_entities_f28 (
	id VARCHAR(64) NOT NULL, 
	tenant_id VARCHAR(128) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	graph_name VARCHAR(200) NOT NULL, 
	entities_json VARCHAR NOT NULL, 
	entity_count INTEGER NOT NULL, 
	edge_count INTEGER NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	audit_checksum VARCHAR(64) NOT NULL, 
	degraded_fallback_used BOOLEAN NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	updated_at VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_f28_tenant_idem UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_f28_tenant_status ON rj_gamma_graph_sync_entities_f28 (tenant_id, status);

CREATE INDEX IF NOT EXISTS ix_rj_gamma_graph_sync_entities_f28_tenant_id ON rj_gamma_graph_sync_entities_f28 (tenant_id);
