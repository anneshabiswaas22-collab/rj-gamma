"""Layer 2 production domain engine for R30-F14 (R24 Hybrid Lexical-Vector Search Adapter)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import time
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f14_hybrid_search import (
    RjGammaSearchDocF14,
    RjGammaSearchSyncCheckpointF14,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "contracts.search.hybrid.http.v1"
EVENT_TYPE = "com.atelier.r30.r24_hybrid_lexical_vector_search_adapter.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r24-hybrid-lexical-vector-search-adapter"

BM25_K1 = 1.5
BM25_B = 0.75
RRF_K = 60
HYBRID_SEARCH_P95_SLA_MS = 45.0
DEFAULT_EMBED_DIM = 32

F14_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F14_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class F14DomainError(Exception):
    """Structured domain error for R30-F14 operations."""

    def __init__(
        self,
        code: str,
        message: str,
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class SearchDocInput(BaseModel):
    doc_key: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=256)
    body_text: str = Field(..., min_length=1, max_length=32000)
    vector: list[float] | None = None

    @field_validator("doc_key", "title", "body_text")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field cannot be blank")
        return cleaned


class HybridCheckpointCreateRequest(BaseModel):
    index_name: str = Field(..., min_length=1, max_length=128)
    documents: list[SearchDocInput] = Field(..., min_length=1, max_length=500)
    embedding_dim: int = Field(default=DEFAULT_EMBED_DIM, ge=4, le=512)
    sync_note: str | None = Field(default=None, max_length=500)

    @field_validator("index_name")
    @classmethod
    def _strip_index_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("index_name cannot be blank")
        return cleaned

    @field_validator("documents")
    @classmethod
    def _unique_doc_keys(cls, docs: list[SearchDocInput]) -> list[SearchDocInput]:
        seen: set[str] = set()
        for doc in docs:
            if doc.doc_key in seen:
                raise ValueError(f"duplicate doc_key: {doc.doc_key}")
            seen.add(doc.doc_key)
        return docs


class HybridCheckpointPatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    status: Literal["SYNCED", "DEGRADED_LEXICAL", "INDEXING", "ARCHIVED"] | None = None
    index_name: str | None = Field(default=None, min_length=1, max_length=128)
    sync_note: str | None = Field(default=None, max_length=500)


class HybridQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=10, ge=1, le=100)
    query_vector: list[float] | None = None
    lexical_only: bool = False

    @field_validator("query")
    @classmethod
    def _strip_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query cannot be blank")
        return cleaned


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def tokenize(text: str) -> list[str]:
    """Tokenize text into lowercase alphanumeric lexical terms."""
    return _TOKEN_RE.findall(text.lower())


def compute_embedding(text: str, dim: int = DEFAULT_EMBED_DIM) -> list[float]:
    """Compute a deterministic L2-normalized signed hashing embedding."""
    tokens = tokenize(text)
    if not tokens:
        return [0.0] * dim

    vec = [0.0] * dim
    features = list(tokens)
    features.extend(f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1))

    for feat in features:
        digest = hashlib.blake2b(feat.encode(), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-12:
        return [0.0] * dim
    return [round(v / norm, 6) for v in vec]


def quantize_int8(vector: list[float]) -> dict[str, Any]:
    """Symmetrically quantize a float vector into signed 8-bit integers [-127, 127]."""
    if not vector:
        return {"q": [], "scale": 1.0, "dim": 0}
    max_abs = max(abs(float(v)) for v in vector)
    if max_abs <= 1e-12:
        return {"q": [0] * len(vector), "scale": 1.0, "dim": len(vector)}
    scale = max_abs / 127.0
    quantized = [max(-127, min(127, round(float(v) / scale))) for v in vector]
    return {"q": quantized, "scale": round(scale, 8), "dim": len(vector)}


def cosine_similarity_int8(q_a: list[int], q_b: list[int]) -> float:
    """Compute cosine similarity between two signed 8-bit quantized vectors."""
    if not q_a or not q_b:
        return 0.0
    length = min(len(q_a), len(q_b))
    dot = 0
    norm_a_sq = 0
    norm_b_sq = 0
    for idx in range(length):
        a = q_a[idx]
        b = q_b[idx]
        dot += a * b
        norm_a_sq += a * a
        norm_b_sq += b * b
    if norm_a_sq == 0 or norm_b_sq == 0:
        return 0.0
    return round(dot / (math.sqrt(norm_a_sq) * math.sqrt(norm_b_sq)), 6)


def score_bm25(
    query_tokens: list[str],
    doc_tokens_list: list[list[str]],
    *,
    k1: float = BM25_K1,
    b: float = BM25_B,
) -> list[float]:
    """Compute Okapi BM25 lexical relevance scores (k1=1.5, b=0.75)."""
    num_docs = len(doc_tokens_list)
    if num_docs == 0 or not query_tokens:
        return [0.0] * num_docs

    doc_lengths = [len(tokens) for tokens in doc_tokens_list]
    avgdl = sum(doc_lengths) / max(num_docs, 1)
    term_freqs = [Counter(tokens) for tokens in doc_tokens_list]
    unique_query_terms = list(dict.fromkeys(query_tokens))

    df: dict[str, int] = {}
    for term in unique_query_terms:
        df[term] = sum(1 for tf in term_freqs if tf.get(term, 0) > 0)

    scores: list[float] = []
    for idx in range(num_docs):
        tf_map = term_freqs[idx]
        dl = doc_lengths[idx]
        denom_norm = k1 * (1.0 - b + b * (dl / max(avgdl, 1e-9)))
        total = 0.0
        for term in unique_query_terms:
            freq = tf_map.get(term, 0)
            if freq <= 0:
                continue
            idf = math.log(((num_docs - df[term] + 0.5) / (df[term] + 0.5)) + 1.0)
            total += idf * ((freq * (k1 + 1.0)) / (freq + denom_norm))
        scores.append(round(total, 6))
    return scores


def fuse_rrf(
    bm25_scores: list[float],
    vector_scores: list[float],
    *,
    k: int = RRF_K,
    degraded_lexical_only: bool = False,
) -> list[dict[str, Any]]:
    """Fuse BM25 lexical ranks and quantized ANN cosine ranks using RRF (k=60)."""
    count = len(bm25_scores)
    if count == 0:
        return []

    bm25_order = sorted(range(count), key=lambda i: (-bm25_scores[i], i))
    bm25_ranks = {doc_idx: rank + 1 for rank, doc_idx in enumerate(bm25_order)}

    if degraded_lexical_only:
        vector_ranks: dict[int, int | None] = {doc_idx: None for doc_idx in range(count)}
    else:
        vec_order = sorted(range(count), key=lambda i: (-vector_scores[i], i))
        vector_ranks = {doc_idx: rank + 1 for rank, doc_idx in enumerate(vec_order)}

    fused: list[dict[str, Any]] = []
    for idx in range(count):
        b_rank = bm25_ranks[idx]
        v_rank = vector_ranks[idx]
        score = 1.0 / (k + b_rank)
        v_score = 0.0
        if v_rank is not None:
            score += 1.0 / (k + v_rank)
            v_score = vector_scores[idx]
        fused.append(
            {
                "index": idx,
                "bm25_score": bm25_scores[idx],
                "bm25_rank": b_rank,
                "vector_score": v_score,
                "vector_rank": v_rank,
                "rrf_score": round(score, 8),
            }
        )

    fused.sort(key=lambda item: (-item["rrf_score"], -item["bm25_score"], item["index"]))
    return fused


def _compute_audit_checksum(
    tenant_id: str,
    checkpoint_id: str,
    version: int,
    payload: dict[str, Any],
) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {
            "tenant_id": tenant_id,
            "checkpoint_id": checkpoint_id,
            "version": version,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaSearchSyncCheckpointF14) -> bool:
    """Verify the HMAC-SHA256 audit seal of a checkpoint row."""
    expected = _compute_audit_checksum(
        row.tenant_id,
        row.id,
        row.version,
        json.loads(row.payload_json),
    )
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: HybridCheckpointCreateRequest) -> str:
    canonical = json.dumps(
        req.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


class HybridSearchAdapterService:
    """Tenant-isolated service managing hybrid lexical-vector checkpoints and queries."""

    def __init__(self) -> None:
        self._degraded_tenants: set[str] = set()

    def set_degraded_mode(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def _is_degraded(self, tenant_id: str, force_degraded: bool) -> bool:
        return (
            force_degraded
            or tenant_id in self._degraded_tenants
            or F14_CIRCUIT_BREAKER.is_open(tenant_id)
        )

    def _serialize(self, row: RjGammaSearchSyncCheckpointF14) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "resource_id": row.id,
            "checkpoint_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "index_name": row.index_name,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            **payload,
        }

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: HybridCheckpointCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        req_hash = _request_hash(req)
        existing = (
            await session.execute(
                select(RjGammaSearchSyncCheckpointF14).where(
                    RjGammaSearchSyncCheckpointF14.tenant_id == tenant_id,
                    RjGammaSearchSyncCheckpointF14.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F14DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with different payload.",
                    http_status=409,
                )
            return self._serialize(existing), False

        checkpoint_id = f"f14_{uuid.uuid4().hex[:16]}"
        now = _utc_now()
        degraded = self._is_degraded(tenant_id, force_degraded)
        status = "DEGRADED_LEXICAL" if degraded else "SYNCED"

        doc_rows: list[RjGammaSearchDocF14] = []
        for doc in req.documents:
            raw_vec = (
                doc.vector
                if doc.vector is not None
                else compute_embedding(f"{doc.title} {doc.body_text}", dim=req.embedding_dim)
            )
            q_payload = quantize_int8(raw_vec)
            doc_rows.append(
                RjGammaSearchDocF14(
                    id=f"f14_doc_{uuid.uuid4().hex[:14]}",
                    checkpoint_id=checkpoint_id,
                    tenant_id=tenant_id,
                    doc_key=doc.doc_key,
                    title=doc.title,
                    body_text=doc.body_text,
                    vector_json=json.dumps(q_payload, separators=(",", ":")),
                    bm25_score=0.0,
                    rrf_score=0.0,
                    created_at=now,
                )
            )

        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=checkpoint_id,
            tenant_id=tenant_id,
            data={
                "action": "checkpoint_synced",
                "index_name": req.index_name,
                "document_count": len(doc_rows),
                "embedding_dim": req.embedding_dim,
                "quantization": "int8_symmetric",
                "status": status,
            },
        )
        payload = {
            "document_count": len(doc_rows),
            "embedding_dim": req.embedding_dim,
            "quantization": "int8_symmetric",
            "bm25_params": {"k1": BM25_K1, "b": BM25_B},
            "rrf_k": RRF_K,
            "sla_p95_ms": HYBRID_SEARCH_P95_SLA_MS,
            "degraded_fallback": degraded,
            "sync_note": req.sync_note,
            "cloudevent": cloudevent,
        }
        checkpoint = RjGammaSearchSyncCheckpointF14(
            id=checkpoint_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=status,
            version=1,
            index_name=req.index_name,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(tenant_id, checkpoint_id, 1, payload),
            created_at=now,
            updated_at=now,
        )
        session.add(checkpoint)
        session.add_all(doc_rows)
        await session.commit()
        return self._serialize(checkpoint), True

    async def list_checkpoints(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        status_filter: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        stmt = (
            select(RjGammaSearchSyncCheckpointF14)
            .where(RjGammaSearchSyncCheckpointF14.tenant_id == tenant_id)
            .order_by(RjGammaSearchSyncCheckpointF14.created_at.desc())
            .limit(max(1, min(limit, 200)))
        )
        if status_filter:
            stmt = stmt.where(RjGammaSearchSyncCheckpointF14.status == status_filter)
        rows = (await session.execute(stmt)).scalars().all()
        items = [self._serialize(row) for row in rows]
        return {
            "schema_version": SCHEMA_VERSION,
            "tenant_id": tenant_id,
            "count": len(items),
            "items": items,
        }

    async def get_checkpoint(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        checkpoint_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaSearchSyncCheckpointF14).where(
                    RjGammaSearchSyncCheckpointF14.id == checkpoint_id,
                    RjGammaSearchSyncCheckpointF14.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F14DomainError(
                "R30_NOT_FOUND",
                "Search sync checkpoint not found.",
                http_status=404,
            )
        return self._serialize(row)

    async def patch_checkpoint(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        checkpoint_id: str,
        req: HybridCheckpointPatchRequest,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaSearchSyncCheckpointF14).where(
                    RjGammaSearchSyncCheckpointF14.id == checkpoint_id,
                    RjGammaSearchSyncCheckpointF14.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F14DomainError(
                "R30_NOT_FOUND",
                "Search sync checkpoint not found.",
                http_status=404,
            )
        if row.version != req.expected_version:
            raise F14DomainError(
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
                http_status=409,
            )

        payload = json.loads(row.payload_json)
        if req.status is not None:
            row.status = req.status
        if req.index_name is not None:
            row.index_name = req.index_name.strip()
        if req.sync_note is not None:
            payload["sync_note"] = req.sync_note

        row.version += 1
        row.updated_at = _utc_now()
        payload["cloudevent"] = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=row.id,
            tenant_id=tenant_id,
            data={
                "action": "checkpoint_updated",
                "index_name": row.index_name,
                "status": row.status,
                "version": row.version,
            },
        )
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id,
            row.id,
            row.version,
            payload,
        )
        await session.commit()
        return self._serialize(row)

    async def execute_query(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        checkpoint_id: str,
        req: HybridQueryRequest,
        force_degraded: bool = False,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        checkpoint = (
            await session.execute(
                select(RjGammaSearchSyncCheckpointF14).where(
                    RjGammaSearchSyncCheckpointF14.id == checkpoint_id,
                    RjGammaSearchSyncCheckpointF14.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if checkpoint is None:
            raise F14DomainError(
                "R30_NOT_FOUND",
                "Search sync checkpoint not found.",
                http_status=404,
            )

        docs = list(
            (
                await session.execute(
                    select(RjGammaSearchDocF14)
                    .where(
                        RjGammaSearchDocF14.checkpoint_id == checkpoint_id,
                        RjGammaSearchDocF14.tenant_id == tenant_id,
                    )
                    .order_by(RjGammaSearchDocF14.doc_key.asc())
                )
            )
            .scalars()
            .all()
        )
        cp_payload = json.loads(checkpoint.payload_json)
        embed_dim = int(cp_payload.get("embedding_dim", DEFAULT_EMBED_DIM))
        degraded = req.lexical_only or self._is_degraded(tenant_id, force_degraded)

        query_tokens = tokenize(req.query)
        doc_tokens_list = [tokenize(f"{d.title} {d.body_text}") for d in docs]
        bm25_scores = score_bm25(query_tokens, doc_tokens_list, k1=BM25_K1, b=BM25_B)

        if degraded:
            vector_scores = [0.0] * len(docs)
            mode = "lexical_only_bm25"
        else:
            q_vec = (
                req.query_vector
                if req.query_vector is not None
                else compute_embedding(req.query, dim=embed_dim)
            )
            q_int8 = quantize_int8(q_vec)["q"]
            vector_scores = []
            for doc in docs:
                stored_q = json.loads(doc.vector_json).get("q", [])
                vector_scores.append(cosine_similarity_int8(q_int8, stored_q))
            mode = "hybrid_bm25_int8_ann_rrf"

        fused = fuse_rrf(
            bm25_scores,
            vector_scores,
            k=RRF_K,
            degraded_lexical_only=degraded,
        )

        score_by_idx = {item["index"]: item for item in fused}
        for idx, doc in enumerate(docs):
            doc.bm25_score = score_by_idx[idx]["bm25_score"]
            doc.rrf_score = score_by_idx[idx]["rrf_score"]
        await session.commit()

        top_items = fused[: req.top_k]
        results = []
        for rank_pos, item in enumerate(top_items, start=1):
            doc = docs[item["index"]]
            results.append(
                {
                    "rank": rank_pos,
                    "doc_id": doc.id,
                    "doc_key": doc.doc_key,
                    "title": doc.title,
                    "body_snippet": doc.body_text[:240],
                    "bm25_score": item["bm25_score"],
                    "bm25_rank": item["bm25_rank"],
                    "vector_score": item["vector_score"],
                    "vector_rank": item["vector_rank"],
                    "rrf_score": item["rrf_score"],
                }
            )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=checkpoint_id,
            tenant_id=tenant_id,
            data={
                "action": "hybrid_query_executed",
                "mode": mode,
                "degraded_fallback": degraded,
                "result_count": len(results),
                "latency_ms": latency_ms,
                "rrf_k": RRF_K,
            },
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "checkpoint_id": checkpoint_id,
            "tenant_id": tenant_id,
            "index_name": checkpoint.index_name,
            "query": req.query,
            "mode": mode,
            "degraded_fallback": degraded,
            "bm25_params": {"k1": BM25_K1, "b": BM25_B},
            "rrf_k": RRF_K,
            "quantization": "int8_symmetric",
            "latency_ms": latency_ms,
            "sla_p95_ms": HYBRID_SEARCH_P95_SLA_MS,
            "sla_within_45ms_p95": latency_ms < HYBRID_SEARCH_P95_SLA_MS,
            "total_indexed_docs": len(docs),
            "results": results,
            "cloudevent": cloudevent,
        }

    async def delete_checkpoint(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        checkpoint_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaSearchSyncCheckpointF14).where(
                    RjGammaSearchSyncCheckpointF14.id == checkpoint_id,
                    RjGammaSearchSyncCheckpointF14.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F14DomainError(
                "R30_NOT_FOUND",
                "Search sync checkpoint not found.",
                http_status=404,
            )

        del_docs_result = await session.execute(
            delete(RjGammaSearchDocF14).where(
                RjGammaSearchDocF14.checkpoint_id == checkpoint_id,
                RjGammaSearchDocF14.tenant_id == tenant_id,
            )
        )
        deleted_docs_count = max(0, int(del_docs_result.rowcount or 0))
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "resource_id": checkpoint_id,
            "tenant_id": tenant_id,
            "deleted": True,
            "deleted_docs_count": deleted_docs_count,
        }
