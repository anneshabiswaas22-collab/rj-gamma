"""Layer 2 core domain service for R30-F28 (R42 LightRAG Multi-Hop Context Enrichment).

Implements:
- Kahn's topological sort DAG cycle validation over entity dependency edges
  (rejects cyclic graphs with HTTP 400 `R30_DAG_CYCLE_DETECTED`).
- Incremental entity and edge extraction from structured specs and optional source text.
- 2-hop BFS graph traversal with hybrid lexical-graph relevance scoring.
- HMAC-SHA256 tamper-evident audit checksums verified via `hmac.compare_digest`.
- Per-tenant sliding-window circuit breaker (5 fails / 30s) and token-bucket rate limiter.
- Idempotency-Key deduplication, optimistic locking (409), cascading delete,
  CloudEvents 1.0 emission, and sub-200ms 2-hop query SLA tracking.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f28_lightrag_graph import (
    RjGammaGraphEdgesF28,
    RjGammaGraphSyncEntitiesF28,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

EVENT_TYPE = "com.atelier.r30.r42_lightrag_multi_hop_context_enrichment.v1"
SCHEMA_VERSION = "contracts.lightrag.graph.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r42-lightrag-multi-hop-context-enrichment"

QUERY_2HOP_SLA_MS = 200.0
_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+")
_EXTRACTION_REL_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9_-]{1,40})\s+"
    r"(depends_on|uses|produces|enriches|references|impacts|owns|connects_to)\s+"
    r"([A-Za-z][A-Za-z0-9_-]{1,40})\b",
    re.IGNORECASE,
)

GraphStatus = Literal["ACTIVE", "DRAFT", "ARCHIVED", "DELETED"]

F28_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F28_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)


class F28DomainError(Exception):
    """Structured domain error for R30-F28."""

    def __init__(
        self,
        http_status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.details = details or {}


class GraphEntitySpec(BaseModel):
    """Validated entity node specification for a LightRAG graph."""

    model_config = ConfigDict(extra="forbid")

    entity_id: str = Field(min_length=1, max_length=128)
    label: str = Field(default="", max_length=200)
    entity_type: str = Field(default="concept", max_length=64)
    summary: str = Field(default="", max_length=1000)
    tags: list[str] = Field(default_factory=list, max_length=32)


class GraphEdgeSpec(BaseModel):
    """Validated directed edge specification for a LightRAG graph."""

    model_config = ConfigDict(extra="forbid")

    source_entity: str = Field(min_length=1, max_length=128)
    target_entity: str = Field(min_length=1, max_length=128)
    relation_type: str = Field(default="related_to", min_length=1, max_length=64)
    weight: float = Field(default=1.0, gt=0.0, le=10.0)


class GraphCreateRequest(BaseModel):
    """Validated request body for creating a LightRAG graph."""

    model_config = ConfigDict(extra="forbid")

    graph_name: str = Field(min_length=1, max_length=200)
    entities: list[GraphEntitySpec] = Field(default_factory=list, max_length=500)
    edges: list[GraphEdgeSpec] = Field(default_factory=list, max_length=1000)
    source_text: str = Field(default="", max_length=16000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class GraphPatchRequest(BaseModel):
    """Validated request body for optimistic-locked incremental graph updates."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    graph_name: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["ACTIVE", "DRAFT", "ARCHIVED"] | None = None
    entities: list[GraphEntitySpec] | None = Field(default=None, max_length=500)
    edges: list[GraphEdgeSpec] | None = Field(default=None, max_length=1000)
    source_text: str | None = Field(default=None, max_length=16000)
    incremental: bool = True


class Query2HopRequest(BaseModel):
    """Validated request body for 2-hop BFS hybrid context enrichment queries."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=500)
    seed_entities: list[str] = Field(default_factory=list, max_length=32)
    max_hops: int = Field(default=2, ge=1, le=2)
    top_k: int = Field(default=10, ge=1, le=50)
    lexical_weight: float = Field(default=0.45, ge=0.0, le=1.0)
    graph_weight: float = Field(default=0.55, ge=0.0, le=1.0)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(data: dict[str, Any] | list[Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _compute_payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _signing_secret() -> bytes:
    return get_validated_signing_secret(
        "RJ_GAMMA_LIGHTRAG_SIGNING_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )


def _compute_audit_checksum(
    *,
    graph_id: str,
    tenant_id: str,
    status: str,
    version: int,
    graph_name: str,
    entities_json: str,
    entity_count: int,
    edge_count: int,
    payload_hash: str,
) -> str:
    material = _canonical_json(
        {
            "id": graph_id,
            "tenant_id": tenant_id,
            "status": status,
            "version": version,
            "graph_name": graph_name,
            "entities_json": entities_json,
            "entity_count": entity_count,
            "edge_count": edge_count,
            "payload_hash": payload_hash,
        }
    )
    return hmac.new(_signing_secret(), material.encode("utf-8"), hashlib.sha256).hexdigest()


def _tokenize(text: str) -> set[str]:
    return {tok.lower() for tok in _TOKEN_RE.findall(text) if len(tok) > 1}


def extract_incremental_entities_and_edges(
    *,
    base_entities: list[dict[str, Any]],
    base_edges: list[dict[str, Any]],
    new_entities: list[GraphEntitySpec] | None,
    new_edges: list[GraphEdgeSpec] | None,
    source_text: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Merge explicit entity/edge specs with deterministic relations extracted from text."""
    entity_map: dict[str, dict[str, Any]] = {}
    for ent in base_entities:
        eid = str(ent["entity_id"]).strip()
        if eid:
            entity_map[eid] = dict(ent)

    for spec in new_entities or []:
        eid = spec.entity_id.strip()
        entity_map[eid] = {
            "entity_id": eid,
            "label": (spec.label or eid).strip(),
            "entity_type": spec.entity_type.strip(),
            "summary": spec.summary.strip(),
            "tags": sorted({t.strip().lower() for t in spec.tags if t.strip()}),
        }

    edge_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ed in base_edges:
        src = str(ed["source_entity"]).strip()
        dst = str(ed["target_entity"]).strip()
        rel = str(ed.get("relation_type", "related_to")).strip()
        if src and dst:
            edge_map[(src, dst, rel)] = {
                "source_entity": src,
                "target_entity": dst,
                "relation_type": rel,
                "weight": float(ed.get("weight", 1.0)),
            }

    for edge_spec in new_edges or []:
        src = edge_spec.source_entity.strip()
        dst = edge_spec.target_entity.strip()
        rel = edge_spec.relation_type.strip()
        edge_map[(src, dst, rel)] = {
            "source_entity": src,
            "target_entity": dst,
            "relation_type": rel,
            "weight": float(edge_spec.weight),
        }

    if source_text.strip():
        for match in _EXTRACTION_REL_RE.finditer(source_text):
            src = match.group(1).strip()
            rel = match.group(2).strip().lower()
            dst = match.group(3).strip()
            edge_map.setdefault(
                (src, dst, rel),
                {
                    "source_entity": src,
                    "target_entity": dst,
                    "relation_type": rel,
                    "weight": 1.0,
                },
            )

    for src, dst, _rel in list(edge_map.keys()):
        if src not in entity_map:
            entity_map[src] = {
                "entity_id": src,
                "label": src,
                "entity_type": "inferred",
                "summary": "",
                "tags": [],
            }
        if dst not in entity_map:
            entity_map[dst] = {
                "entity_id": dst,
                "label": dst,
                "entity_type": "inferred",
                "summary": "",
                "tags": [],
            }

    entities = [entity_map[k] for k in sorted(entity_map)]
    edges = [edge_map[k] for k in sorted(edge_map)]
    return entities, edges


def kahn_validate_entity_dag(
    entities: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> tuple[list[str], list[list[str]]]:
    """Validate that directed entity dependency edges form a DAG using Kahn's algorithm.

    Returns `(topological_order, depth_waves)`.
    Raises `F28DomainError(400, "R30_DAG_CYCLE_DETECTED", ...)` if any cycle is found.
    """
    node_set: set[str] = {str(e["entity_id"]).strip() for e in entities if str(e["entity_id"]).strip()}
    for edge in edges:
        src = str(edge["source_entity"]).strip()
        dst = str(edge["target_entity"]).strip()
        if src:
            node_set.add(src)
        if dst:
            node_set.add(dst)

    nodes = sorted(node_set)
    adjacency: dict[str, set[str]] = {n: set() for n in nodes}
    in_degree: dict[str, int] = dict.fromkeys(nodes, 0)

    for edge in edges:
        src = str(edge["source_entity"]).strip()
        dst = str(edge["target_entity"]).strip()
        if not src or not dst:
            continue
        if src == dst:
            raise F28DomainError(
                400,
                "R30_DAG_CYCLE_DETECTED",
                f"Entity dependency cycle detected: self-loop on '{src}'.",
                {"cycle_nodes": [src]},
            )
        if dst not in adjacency[src]:
            adjacency[src].add(dst)
            in_degree[dst] += 1

    queue: deque[str] = deque(sorted(n for n in nodes if in_degree[n] == 0))
    topo_order: list[str] = []
    waves: list[list[str]] = []

    while queue:
        wave = list(queue)
        queue.clear()
        waves.append(wave)
        next_ready: list[str] = []
        for node in wave:
            topo_order.append(node)
            for neighbor in sorted(adjacency[node]):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    next_ready.append(neighbor)
        queue.extend(sorted(next_ready))

    if len(topo_order) != len(nodes):
        cycle_nodes = sorted(n for n in nodes if in_degree[n] > 0)
        raise F28DomainError(
            400,
            "R30_DAG_CYCLE_DETECTED",
            "Entity dependency graph contains a cycle.",
            {"cycle_nodes": cycle_nodes},
        )

    return topo_order, waves


def run_2hop_hybrid_query(
    *,
    entities: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    query: str,
    seed_entities: list[str],
    max_hops: int = 2,
    top_k: int = 10,
    lexical_weight: float = 0.45,
    graph_weight: float = 0.55,
) -> dict[str, Any]:
    """Execute 2-hop BFS traversal with hybrid lexical + graph relevance scoring."""
    entity_by_id = {str(e["entity_id"]): e for e in entities}
    query_tokens = _tokenize(query)

    # Build undirected adjacency for multi-hop context enrichment.
    adj: dict[str, list[dict[str, Any]]] = {eid: [] for eid in entity_by_id}
    for edge in edges:
        src = str(edge["source_entity"])
        dst = str(edge["target_entity"])
        w = float(edge.get("weight", 1.0))
        rel = str(edge.get("relation_type", "related_to"))
        if src in adj and dst in entity_by_id:
            adj[src].append({"neighbor": dst, "relation_type": rel, "weight": w, "direction": "out"})
        if dst in adj and src in entity_by_id:
            adj[dst].append({"neighbor": src, "relation_type": rel, "weight": w, "direction": "in"})

    def _lexical_score(entity: dict[str, Any]) -> float:
        if not query_tokens:
            return 0.0
        haystack = " ".join(
            [
                str(entity.get("entity_id", "")),
                str(entity.get("label", "")),
                str(entity.get("entity_type", "")),
                str(entity.get("summary", "")),
                " ".join(str(t) for t in entity.get("tags", [])),
            ]
        )
        ent_tokens = _tokenize(haystack)
        if not ent_tokens:
            return 0.0
        overlap = len(query_tokens & ent_tokens)
        return round(overlap / len(query_tokens), 4)

    lexical_scores = {eid: _lexical_score(ent) for eid, ent in entity_by_id.items()}

    degraded_fallback_used = False
    valid_seeds = [s.strip() for s in seed_entities if s.strip() in entity_by_id]
    if not valid_seeds:
        ranked_lex = sorted(
            lexical_scores.items(),
            key=lambda item: (-item[1], item[0]),
        )
        valid_seeds = [eid for eid, score in ranked_lex if score > 0.0][:3]
        if not valid_seeds and entity_by_id:
            degraded_fallback_used = True
            valid_seeds = sorted(entity_by_id.keys())[:1]

    # BFS up to max_hops tracking shortest hop distance and best accumulated path weight.
    hop_distance: dict[str, int] = {}
    graph_score_raw: dict[str, float] = {}
    bfs_queue: deque[tuple[str, int, float]] = deque()
    for seed in valid_seeds:
        hop_distance[seed] = 0
        graph_score_raw[seed] = 1.0
        bfs_queue.append((seed, 0, 1.0))

    subgraph_nodes: set[str] = set(valid_seeds)
    while bfs_queue:
        current, hop, path_score = bfs_queue.popleft()
        if hop >= max_hops:
            continue
        for link in adj.get(current, []):
            neighbor = link["neighbor"]
            next_hop = hop + 1
            decay = 0.65 if next_hop == 1 else 0.35
            candidate_score = round(path_score * decay * min(link["weight"], 2.0), 4)
            if neighbor not in hop_distance or next_hop < hop_distance[neighbor]:
                hop_distance[neighbor] = next_hop
                graph_score_raw[neighbor] = max(graph_score_raw.get(neighbor, 0.0), candidate_score)
                bfs_queue.append((neighbor, next_hop, candidate_score))
                subgraph_nodes.add(neighbor)
            else:
                graph_score_raw[neighbor] = max(graph_score_raw.get(neighbor, 0.0), candidate_score)

    max_graph_score = max(graph_score_raw.values(), default=1.0) or 1.0
    total_w = lexical_weight + graph_weight
    norm_lex_w = lexical_weight / total_w if total_w > 0 else 0.5
    norm_graph_w = graph_weight / total_w if total_w > 0 else 0.5

    ranked_entities: list[dict[str, Any]] = []
    for eid in subgraph_nodes:
        ent = entity_by_id[eid]
        lex = lexical_scores.get(eid, 0.0)
        g_norm = round(min(graph_score_raw.get(eid, 0.0) / max_graph_score, 1.0), 4)
        hybrid = round((norm_lex_w * lex) + (norm_graph_w * g_norm), 4)
        ranked_entities.append(
            {
                "entity_id": eid,
                "label": ent.get("label", eid),
                "entity_type": ent.get("entity_type", "concept"),
                "summary": ent.get("summary", ""),
                "hop_distance": hop_distance.get(eid, 0),
                "lexical_score": lex,
                "graph_score": g_norm,
                "hybrid_score": hybrid,
            }
        )

    ranked_entities.sort(key=lambda item: (-item["hybrid_score"], item["hop_distance"], item["entity_id"]))
    top_entities = ranked_entities[:top_k]

    subgraph_edges = [
        {
            "source_entity": e["source_entity"],
            "target_entity": e["target_entity"],
            "relation_type": e.get("relation_type", "related_to"),
            "weight": float(e.get("weight", 1.0)),
        }
        for e in edges
        if e["source_entity"] in subgraph_nodes and e["target_entity"] in subgraph_nodes
    ]

    return {
        "query": query,
        "seed_entities": valid_seeds,
        "max_hops": max_hops,
        "degraded_fallback_used": degraded_fallback_used,
        "ranked_entities": top_entities,
        "subgraph": {
            "nodes": [entity_by_id[nid] for nid in sorted(subgraph_nodes)],
            "edges": subgraph_edges,
            "node_count": len(subgraph_nodes),
            "edge_count": len(subgraph_edges),
        },
    }


def _serialize_edge(row: RjGammaGraphEdgesF28) -> dict[str, Any]:
    return {
        "id": row.id,
        "graph_id": row.graph_id,
        "tenant_id": row.tenant_id,
        "source_entity": row.source_entity,
        "target_entity": row.target_entity,
        "relation_type": row.relation_type,
        "weight": row.weight,
        "created_at": row.created_at,
    }


def _serialize_graph(
    row: RjGammaGraphSyncEntitiesF28,
    edge_rows: list[RjGammaGraphEdgesF28],
) -> dict[str, Any]:
    expected_checksum = _compute_audit_checksum(
        graph_id=row.id,
        tenant_id=row.tenant_id,
        status=row.status,
        version=row.version,
        graph_name=row.graph_name,
        entities_json=row.entities_json,
        entity_count=row.entity_count,
        edge_count=row.edge_count,
        payload_hash=row.payload_hash,
    )
    checksum_valid = hmac.compare_digest(expected_checksum, row.audit_checksum)
    entities = json.loads(row.entities_json)
    edges_data = [_serialize_edge(e) for e in edge_rows]
    topo_order, waves = kahn_validate_entity_dag(entities, edges_data)

    data = {
        "schema_version": SCHEMA_VERSION,
        "graph_id": row.id,
        "tenant_id": row.tenant_id,
        "status": row.status,
        "version": row.version,
        "graph_name": row.graph_name,
        "entities": entities,
        "edges": edges_data,
        "entity_count": row.entity_count,
        "edge_count": row.edge_count,
        "dag_validation": {
            "algorithm": "kahns_topological_sort",
            "topological_order": topo_order,
            "execution_waves": waves,
            "wave_count": len(waves),
            "dag_valid": True,
        },
        "payload_hash": row.payload_hash,
        "audit_checksum": row.audit_checksum,
        "checksum_valid": checksum_valid,
        "degraded_fallback_used": row.degraded_fallback_used,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    cloudevent = build_cloudevent(
        event_type=EVENT_TYPE,
        source=EVENT_SOURCE,
        subject=row.id,
        tenant_id=row.tenant_id,
        data=data,
    )
    return {**data, "cloudevent": cloudevent}


class LightRagGraphService:
    """Production service for R30-F28 LightRAG multi-hop context enrichment."""

    async def _load_edges(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        graph_id: str,
    ) -> list[RjGammaGraphEdgesF28]:
        return list(
            (
                await session.execute(
                    select(RjGammaGraphEdgesF28)
                    .where(
                        RjGammaGraphEdgesF28.graph_id == graph_id,
                        RjGammaGraphEdgesF28.tenant_id == tenant_id,
                    )
                    .order_by(
                        RjGammaGraphEdgesF28.source_entity.asc(),
                        RjGammaGraphEdgesF28.target_entity.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )

    async def _get_active_graph(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        graph_id: str,
    ) -> RjGammaGraphSyncEntitiesF28:
        row = (
            await session.execute(
                select(RjGammaGraphSyncEntitiesF28).where(
                    RjGammaGraphSyncEntitiesF28.id == graph_id,
                    RjGammaGraphSyncEntitiesF28.tenant_id == tenant_id,
                    RjGammaGraphSyncEntitiesF28.status != "DELETED",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F28DomainError(
                404,
                "R30_GRAPH_NOT_FOUND",
                "LightRAG graph not found for this tenant.",
            )
        return row

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: GraphCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if F28_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F28DomainError(
                503,
                "R30_CIRCUIT_OPEN",
                "LightRAG graph circuit breaker is temporarily open for this tenant.",
            )

        entities, edges = extract_incremental_entities_and_edges(
            base_entities=[],
            base_edges=[],
            new_entities=req.entities,
            new_edges=req.edges,
            source_text=req.source_text,
        )
        kahn_validate_entity_dag(entities, edges)

        payload_obj = {
            "graph_name": req.graph_name,
            "entities": entities,
            "edges": edges,
            "source_text": req.source_text,
            "metadata": req.metadata,
        }
        payload_hash = _compute_payload_hash(payload_obj)

        existing = (
            await session.execute(
                select(RjGammaGraphSyncEntitiesF28).where(
                    RjGammaGraphSyncEntitiesF28.tenant_id == tenant_id,
                    RjGammaGraphSyncEntitiesF28.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.payload_hash != payload_hash:
                raise F28DomainError(
                    409,
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key was already used with a different request payload.",
                )
            edge_rows = await self._load_edges(
                session=session,
                tenant_id=tenant_id,
                graph_id=existing.id,
            )
            return _serialize_graph(existing, edge_rows), False

        now_iso = _utc_now_iso()
        graph_id = f"lrg_{uuid.uuid4().hex[:20]}"
        entities_json = _canonical_json(entities)
        checksum = _compute_audit_checksum(
            graph_id=graph_id,
            tenant_id=tenant_id,
            status="ACTIVE",
            version=1,
            graph_name=req.graph_name,
            entities_json=entities_json,
            entity_count=len(entities),
            edge_count=len(edges),
            payload_hash=payload_hash,
        )
        row = RjGammaGraphSyncEntitiesF28(
            id=graph_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status="ACTIVE",
            version=1,
            graph_name=req.graph_name,
            entities_json=entities_json,
            entity_count=len(entities),
            edge_count=len(edges),
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=False,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        edge_rows: list[RjGammaGraphEdgesF28] = []
        for edge in edges:
            e_row = RjGammaGraphEdgesF28(
                id=f"edg_{uuid.uuid4().hex[:20]}",
                graph_id=graph_id,
                tenant_id=tenant_id,
                source_entity=edge["source_entity"],
                target_entity=edge["target_entity"],
                relation_type=edge["relation_type"],
                weight=float(edge["weight"]),
                created_at=now_iso,
            )
            session.add(e_row)
            edge_rows.append(e_row)

        await session.commit()
        await session.refresh(row)
        F28_CIRCUIT_BREAKER.record_success(tenant_id)
        return _serialize_graph(row, edge_rows), True

    async def list_graphs(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        rows = (
            (
                await session.execute(
                    select(RjGammaGraphSyncEntitiesF28)
                    .where(
                        RjGammaGraphSyncEntitiesF28.tenant_id == tenant_id,
                        RjGammaGraphSyncEntitiesF28.status != "DELETED",
                    )
                    .order_by(RjGammaGraphSyncEntitiesF28.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        results: list[dict[str, Any]] = []
        for row in rows:
            edge_rows = await self._load_edges(
                session=session,
                tenant_id=tenant_id,
                graph_id=row.id,
            )
            results.append(_serialize_graph(row, edge_rows))
        return results

    async def get_graph(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        graph_id: str,
    ) -> dict[str, Any]:
        row = await self._get_active_graph(
            session=session,
            tenant_id=tenant_id,
            graph_id=graph_id,
        )
        edge_rows = await self._load_edges(
            session=session,
            tenant_id=tenant_id,
            graph_id=graph_id,
        )
        return _serialize_graph(row, edge_rows)

    async def patch_graph(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        graph_id: str,
        req: GraphPatchRequest,
    ) -> dict[str, Any]:
        row = await self._get_active_graph(
            session=session,
            tenant_id=tenant_id,
            graph_id=graph_id,
        )
        if row.version != req.expected_version:
            raise F28DomainError(
                409,
                "R30_OPTIMISTIC_LOCK_CONFLICT",
                "Graph version mismatch; reload and retry.",
                {"expected_version": req.expected_version, "current_version": row.version},
            )

        existing_entities = json.loads(row.entities_json)
        existing_edge_rows = await self._load_edges(
            session=session,
            tenant_id=tenant_id,
            graph_id=graph_id,
        )
        existing_edges = [
            {
                "source_entity": e.source_entity,
                "target_entity": e.target_entity,
                "relation_type": e.relation_type,
                "weight": e.weight,
            }
            for e in existing_edge_rows
        ]

        if req.graph_name is not None:
            row.graph_name = req.graph_name
        if req.status is not None:
            row.status = req.status

        if req.entities is not None or req.edges is not None or req.source_text is not None:
            base_entities = existing_entities if req.incremental else []
            base_edges = existing_edges if req.incremental else []
            entities, edges = extract_incremental_entities_and_edges(
                base_entities=base_entities,
                base_edges=base_edges,
                new_entities=req.entities,
                new_edges=req.edges,
                source_text=req.source_text or "",
            )
            kahn_validate_entity_dag(entities, edges)

            await session.execute(
                delete(RjGammaGraphEdgesF28).where(
                    RjGammaGraphEdgesF28.graph_id == graph_id,
                    RjGammaGraphEdgesF28.tenant_id == tenant_id,
                )
            )
            now_iso = _utc_now_iso()
            for edge in edges:
                session.add(
                    RjGammaGraphEdgesF28(
                        id=f"edg_{uuid.uuid4().hex[:20]}",
                        graph_id=graph_id,
                        tenant_id=tenant_id,
                        source_entity=edge["source_entity"],
                        target_entity=edge["target_entity"],
                        relation_type=edge["relation_type"],
                        weight=float(edge["weight"]),
                        created_at=now_iso,
                    )
                )
            row.entities_json = _canonical_json(entities)
            row.entity_count = len(entities)
            row.edge_count = len(edges)
            row.payload_hash = _compute_payload_hash(
                {
                    "graph_name": row.graph_name,
                    "entities": entities,
                    "edges": edges,
                }
            )

        row.version += 1
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            graph_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            graph_name=row.graph_name,
            entities_json=row.entities_json,
            entity_count=row.entity_count,
            edge_count=row.edge_count,
            payload_hash=row.payload_hash,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

        refreshed_edges = await self._load_edges(
            session=session,
            tenant_id=tenant_id,
            graph_id=graph_id,
        )
        return _serialize_graph(row, refreshed_edges)

    async def query_2hop(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        graph_id: str,
        req: Query2HopRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        if F28_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F28DomainError(
                503,
                "R30_CIRCUIT_OPEN",
                "LightRAG graph circuit breaker is temporarily open for this tenant.",
            )

        row = await self._get_active_graph(
            session=session,
            tenant_id=tenant_id,
            graph_id=graph_id,
        )
        edge_rows = await self._load_edges(
            session=session,
            tenant_id=tenant_id,
            graph_id=graph_id,
        )
        entities = json.loads(row.entities_json)
        edges = [_serialize_edge(e) for e in edge_rows]

        result = run_2hop_hybrid_query(
            entities=entities,
            edges=edges,
            query=req.query,
            seed_entities=req.seed_entities,
            max_hops=req.max_hops,
            top_k=req.top_k,
            lexical_weight=req.lexical_weight,
            graph_weight=req.graph_weight,
        )
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)

        if result["degraded_fallback_used"] != row.degraded_fallback_used:
            row.degraded_fallback_used = result["degraded_fallback_used"]
            row.updated_at = _utc_now_iso()
            session.add(row)
            await session.commit()

        F28_CIRCUIT_BREAKER.record_success(tenant_id)
        return {
            "schema_version": SCHEMA_VERSION,
            "graph_id": row.id,
            "tenant_id": row.tenant_id,
            **result,
            "latency_ms": latency_ms,
            "sla_ms": QUERY_2HOP_SLA_MS,
            "sla_ok": latency_ms < QUERY_2HOP_SLA_MS,
        }

    async def delete_graph(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        graph_id: str,
    ) -> dict[str, Any]:
        row = await self._get_active_graph(
            session=session,
            tenant_id=tenant_id,
            graph_id=graph_id,
        )
        await session.execute(
            delete(RjGammaGraphEdgesF28).where(
                RjGammaGraphEdgesF28.graph_id == graph_id,
                RjGammaGraphEdgesF28.tenant_id == tenant_id,
            )
        )
        row.status = "DELETED"
        row.edge_count = 0
        row.version += 1
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            graph_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            graph_name=row.graph_name,
            entities_json=row.entities_json,
            entity_count=row.entity_count,
            edge_count=row.edge_count,
            payload_hash=row.payload_hash,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

        return {
            "schema_version": SCHEMA_VERSION,
            "graph_id": row.id,
            "tenant_id": row.tenant_id,
            "status": row.status,
            "version": row.version,
            "audit_checksum": row.audit_checksum,
            "cascaded_edges_deleted": True,
        }
