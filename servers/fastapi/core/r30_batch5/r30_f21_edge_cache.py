"""Layer 2 core domain service for R30-F21 (Edge Caching, Streaming & Latency Optimization).

Implements:
- Deterministic SHA-256 cache-key and strong ETag generator.
- Stale-while-revalidate (SWR) Cache-Control directive builder.
- Surrogate-key purge/invalidation with immutable metric history.
- <40ms edge latency budget SLA evaluation.
- Idempotent creation, optimistic locking, tamper-evident HMAC audit checksums, and CloudEvents 1.0.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f21_edge_cache import (
    RjGammaEdgeCacheMetricF21,
    RjGammaEdgeCachePolicyF21,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

EVENT_TYPE = "com.atelier.r30.edge_caching_streaming_latency_optimization.v1"
SCHEMA_VERSION = "internal.core.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/edge-caching-streaming-latency-optimization"

EDGE_LATENCY_SLA_MS = 40.0

PolicyStatus = Literal["ACTIVE", "PAUSED", "PURGED", "DELETED"]
CacheStatus = Literal["HIT", "MISS", "STALE", "BYPASS", "PURGED"]

F21_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F21_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)


class F21DomainError(Exception):
    """Structured domain error for R30-F21."""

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


class EdgeCachePolicyCreateRequest(BaseModel):
    """Validated request body for creating an edge caching policy."""

    model_config = ConfigDict(extra="forbid")

    origin_path: str = Field(min_length=1, max_length=512)
    ttl_seconds: int = Field(default=60, ge=0, le=86_400)
    swr_seconds: int = Field(default=300, ge=0, le=604_800)
    surrogate_keys: list[str] = Field(default_factory=list, max_length=32)
    vary_headers: list[str] = Field(default_factory=lambda: ["Accept-Encoding"], max_length=16)
    streaming_enabled: bool = True
    public_cache: bool = True
    sample_payload: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class EdgeCachePolicyPatchRequest(BaseModel):
    """Validated request body for optimistic-locked edge cache policy updates."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    origin_path: str | None = Field(default=None, min_length=1, max_length=512)
    ttl_seconds: int | None = Field(default=None, ge=0, le=86_400)
    swr_seconds: int | None = Field(default=None, ge=0, le=604_800)
    status: Literal["ACTIVE", "PAUSED"] | None = None
    vary_headers: list[str] | None = Field(default=None, max_length=16)
    streaming_enabled: bool | None = None
    metadata: dict[str, Any] | None = None


class EdgeCachePurgeRequest(BaseModel):
    """Validated request body for surrogate-key purge/invalidation."""

    model_config = ConfigDict(extra="forbid")

    surrogate_keys: list[str] = Field(default_factory=list, max_length=64)
    reason: str = Field(default="manual_invalidation", min_length=1, max_length=256)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _compute_request_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


def _normalize_origin_path(origin_path: str) -> str:
    cleaned = origin_path.strip()
    if not cleaned.startswith("/"):
        return f"/{cleaned}"
    return cleaned


def compute_cache_key(
    *,
    tenant_id: str,
    origin_path: str,
    vary_headers: list[str] | None = None,
) -> str:
    """Generate a deterministic SHA-256 edge cache key scoped to tenant and vary headers."""
    normalized_vary = sorted({h.strip().lower() for h in (vary_headers or []) if h.strip()})
    material = _canonical_json(
        {
            "tenant_id": tenant_id,
            "origin_path": _normalize_origin_path(origin_path),
            "vary_headers": normalized_vary,
        }
    )
    return hashlib.sha256(material.encode()).hexdigest()


def compute_strong_etag(content: bytes | str | dict[str, Any]) -> tuple[str, str]:
    """Compute a deterministic SHA-256 digest and RFC 9110 strong ETag header value."""
    if isinstance(content, bytes):
        raw = content
    elif isinstance(content, str):
        raw = content.encode()
    else:
        raw = _canonical_json(content).encode()
    digest = hashlib.sha256(raw).hexdigest()
    return digest, f'"{digest}"'


def build_cache_control_header(
    ttl_seconds: int,
    swr_seconds: int,
    *,
    public_cache: bool = True,
) -> str:
    """Build a Cache-Control header directive with stale-while-revalidate (SWR)."""
    scope = "public" if public_cache else "private"
    safe_ttl = max(0, ttl_seconds)
    safe_swr = max(0, swr_seconds)
    return f"{scope}, max-age={safe_ttl}, s-maxage={safe_ttl}, stale-while-revalidate={safe_swr}"


def derive_surrogate_key(tenant_id: str, origin_path: str, custom_key: str | None = None) -> str:
    """Derive a deterministic surrogate key bounded to 128 chars."""
    if custom_key and custom_key.strip():
        return custom_key.strip()[:128]
    digest = hashlib.sha256(f"{tenant_id}:{_normalize_origin_path(origin_path)}".encode()).hexdigest()
    return f"sk_{digest[:24]}"


def evaluate_edge_latency_sla(edge_latency_ms: float) -> bool:
    """Evaluate whether measured edge latency satisfies the <40ms budget SLA."""
    return edge_latency_ms < EDGE_LATENCY_SLA_MS


def _compute_audit_checksum(
    *,
    policy_id: str,
    tenant_id: str,
    status: str,
    version: int,
    origin_path: str,
    ttl_seconds: int,
    swr_seconds: int,
    payload_json: str,
) -> str:
    secret = get_validated_signing_secret(
        "RJ_GAMMA_EDGE_CACHE_SIGNING_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )
    material = _canonical_json(
        {
            "id": policy_id,
            "tenant_id": tenant_id,
            "status": status,
            "version": version,
            "origin_path": origin_path,
            "ttl_seconds": ttl_seconds,
            "swr_seconds": swr_seconds,
            "payload_json": payload_json,
        }
    )
    return hmac.new(secret, material.encode(), hashlib.sha256).hexdigest()


def _serialize_metric(row: RjGammaEdgeCacheMetricF21) -> dict[str, Any]:
    latency_ms = round(float(row.edge_latency_ms), 3)
    return {
        "id": row.id,
        "policy_id": row.policy_id,
        "tenant_id": row.tenant_id,
        "surrogate_key": row.surrogate_key,
        "etag_sha256": row.etag_sha256,
        "etag": f'"{row.etag_sha256}"',
        "edge_latency_ms": latency_ms,
        "edge_sla_ok": evaluate_edge_latency_sla(latency_ms),
        "cache_status": row.cache_status,
        "created_at": row.created_at,
    }


def _serialize_policy(
    row: RjGammaEdgeCachePolicyF21,
    *,
    edge_latency_ms: float = 0.0,
    recent_metrics: list[RjGammaEdgeCacheMetricF21] | None = None,
) -> dict[str, Any]:
    expected_checksum = _compute_audit_checksum(
        policy_id=row.id,
        tenant_id=row.tenant_id,
        status=row.status,
        version=row.version,
        origin_path=row.origin_path,
        ttl_seconds=row.ttl_seconds,
        swr_seconds=row.swr_seconds,
        payload_json=row.payload_json,
    )
    checksum_valid = hmac.compare_digest(expected_checksum, row.audit_checksum)
    payload_obj = json.loads(row.payload_json)
    vary_headers = list(payload_obj.get("vary_headers", []))
    surrogate_keys = list(payload_obj.get("surrogate_keys", []))
    public_cache = bool(payload_obj.get("public_cache", True))
    cache_key = compute_cache_key(
        tenant_id=row.tenant_id,
        origin_path=row.origin_path,
        vary_headers=vary_headers,
    )
    etag_sha256, etag = compute_strong_etag(
        {
            "policy_id": row.id,
            "version": row.version,
            "origin_path": row.origin_path,
            "ttl_seconds": row.ttl_seconds,
            "swr_seconds": row.swr_seconds,
            "sample_payload": payload_obj.get("sample_payload", {}),
        }
    )
    cache_control = build_cache_control_header(
        row.ttl_seconds,
        row.swr_seconds,
        public_cache=public_cache,
    )
    latency_ms = round(edge_latency_ms, 3)

    data: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "policy_id": row.id,
        "tenant_id": row.tenant_id,
        "status": row.status,
        "version": row.version,
        "origin_path": row.origin_path,
        "ttl_seconds": row.ttl_seconds,
        "swr_seconds": row.swr_seconds,
        "cache_key": cache_key,
        "etag_sha256": etag_sha256,
        "etag": etag,
        "cache_control": cache_control,
        "surrogate_keys": surrogate_keys,
        "vary_headers": vary_headers,
        "streaming_enabled": bool(payload_obj.get("streaming_enabled", True)),
        "public_cache": public_cache,
        "edge_latency_ms": latency_ms,
        "edge_sla_budget_ms": EDGE_LATENCY_SLA_MS,
        "edge_sla_ok": evaluate_edge_latency_sla(latency_ms),
        "metrics": [_serialize_metric(m) for m in (recent_metrics or [])],
        "audit_checksum": row.audit_checksum,
        "checksum_valid": checksum_valid,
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


class EdgeCacheService:
    """Production service for R30-F21 edge caching, streaming, and latency SLA evaluation."""

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: EdgeCachePolicyCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        if F21_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F21DomainError(
                503,
                "R30_CIRCUIT_OPEN",
                "Edge cache circuit breaker is temporarily open for this tenant.",
            )

        origin_path = _normalize_origin_path(req.origin_path)
        resolved_surrogates = sorted(
            {derive_surrogate_key(tenant_id, origin_path, key) for key in req.surrogate_keys}
        )
        if not resolved_surrogates:
            resolved_surrogates = [derive_surrogate_key(tenant_id, origin_path)]
        resolved_vary = sorted({h.strip().lower() for h in req.vary_headers if h.strip()})

        req_payload = {
            "origin_path": origin_path,
            "ttl_seconds": req.ttl_seconds,
            "swr_seconds": req.swr_seconds,
            "surrogate_keys": resolved_surrogates,
            "vary_headers": resolved_vary,
            "streaming_enabled": req.streaming_enabled,
            "public_cache": req.public_cache,
            "sample_payload": req.sample_payload,
            "metadata": req.metadata,
        }
        req_hash = _compute_request_hash(req_payload)

        existing = (
            await session.execute(
                select(RjGammaEdgeCachePolicyF21).where(
                    RjGammaEdgeCachePolicyF21.tenant_id == tenant_id,
                    RjGammaEdgeCachePolicyF21.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()

        if existing is not None:
            if existing.request_hash != req_hash:
                raise F21DomainError(
                    409,
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key was already used with a different request payload.",
                )
            metrics = await self._load_recent_metrics(
                session=session,
                tenant_id=tenant_id,
                policy_id=existing.id,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return _serialize_policy(existing, edge_latency_ms=elapsed_ms, recent_metrics=metrics), False

        now_iso = _utc_now_iso()
        policy_id = f"ecp_{uuid.uuid4().hex[:20]}"
        payload_json = _canonical_json(req_payload)
        checksum = _compute_audit_checksum(
            policy_id=policy_id,
            tenant_id=tenant_id,
            status="ACTIVE",
            version=1,
            origin_path=origin_path,
            ttl_seconds=req.ttl_seconds,
            swr_seconds=req.swr_seconds,
            payload_json=payload_json,
        )
        etag_sha256, _ = compute_strong_etag(
            {
                "policy_id": policy_id,
                "version": 1,
                "origin_path": origin_path,
                "ttl_seconds": req.ttl_seconds,
                "swr_seconds": req.swr_seconds,
                "sample_payload": req.sample_payload,
            }
        )

        row = RjGammaEdgeCachePolicyF21(
            id=policy_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status="ACTIVE",
            version=1,
            origin_path=origin_path,
            ttl_seconds=req.ttl_seconds,
            swr_seconds=req.swr_seconds,
            payload_json=payload_json,
            audit_checksum=checksum,
            created_at=now_iso,
            updated_at=now_iso,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        metric_row = RjGammaEdgeCacheMetricF21(
            id=f"ecm_{uuid.uuid4().hex[:20]}",
            policy_id=policy_id,
            tenant_id=tenant_id,
            surrogate_key=resolved_surrogates[0],
            etag_sha256=etag_sha256,
            edge_latency_ms=round(elapsed_ms, 3),
            cache_status="MISS",
            created_at=now_iso,
        )
        session.add(row)
        session.add(metric_row)
        await session.commit()
        await session.refresh(row)
        await session.refresh(metric_row)
        F21_CIRCUIT_BREAKER.record_success(tenant_id)
        return _serialize_policy(row, edge_latency_ms=elapsed_ms, recent_metrics=[metric_row]), True

    async def _load_recent_metrics(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
        limit: int = 20,
    ) -> list[RjGammaEdgeCacheMetricF21]:
        return list(
            (
                await session.execute(
                    select(RjGammaEdgeCacheMetricF21)
                    .where(
                        RjGammaEdgeCacheMetricF21.tenant_id == tenant_id,
                        RjGammaEdgeCacheMetricF21.policy_id == policy_id,
                    )
                    .order_by(RjGammaEdgeCacheMetricF21.created_at.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )

    async def _get_active_row(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
    ) -> RjGammaEdgeCachePolicyF21:
        row = (
            await session.execute(
                select(RjGammaEdgeCachePolicyF21).where(
                    RjGammaEdgeCachePolicyF21.id == policy_id,
                    RjGammaEdgeCachePolicyF21.tenant_id == tenant_id,
                    RjGammaEdgeCachePolicyF21.status != "DELETED",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F21DomainError(
                404,
                "R30_POLICY_NOT_FOUND",
                "Edge cache policy not found for this tenant.",
            )
        return row

    async def list_policies(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        started = time.perf_counter()
        rows = (
            (
                await session.execute(
                    select(RjGammaEdgeCachePolicyF21)
                    .where(
                        RjGammaEdgeCachePolicyF21.tenant_id == tenant_id,
                        RjGammaEdgeCachePolicyF21.status != "DELETED",
                    )
                    .order_by(RjGammaEdgeCachePolicyF21.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return [_serialize_policy(row, edge_latency_ms=elapsed_ms) for row in rows]

    async def get_policy(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_active_row(
            session=session,
            tenant_id=tenant_id,
            policy_id=policy_id,
        )
        metrics = await self._load_recent_metrics(
            session=session,
            tenant_id=tenant_id,
            policy_id=row.id,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_policy(row, edge_latency_ms=elapsed_ms, recent_metrics=metrics)

    async def patch_policy(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
        req: EdgeCachePolicyPatchRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_active_row(
            session=session,
            tenant_id=tenant_id,
            policy_id=policy_id,
        )
        if row.version != req.expected_version:
            raise F21DomainError(
                409,
                "R30_OPTIMISTIC_LOCK_CONFLICT",
                "Edge cache policy version mismatch; reload and retry.",
                {"expected_version": req.expected_version, "current_version": row.version},
            )

        payload_obj = json.loads(row.payload_json)
        if req.origin_path is not None:
            row.origin_path = _normalize_origin_path(req.origin_path)
            payload_obj["origin_path"] = row.origin_path
        if req.ttl_seconds is not None:
            row.ttl_seconds = req.ttl_seconds
            payload_obj["ttl_seconds"] = req.ttl_seconds
        if req.swr_seconds is not None:
            row.swr_seconds = req.swr_seconds
            payload_obj["swr_seconds"] = req.swr_seconds
        if req.status is not None:
            row.status = req.status
        if req.vary_headers is not None:
            payload_obj["vary_headers"] = sorted({h.strip().lower() for h in req.vary_headers if h.strip()})
        if req.streaming_enabled is not None:
            payload_obj["streaming_enabled"] = req.streaming_enabled
        if req.metadata is not None:
            payload_obj["metadata"] = req.metadata

        row.version += 1
        row.payload_json = _canonical_json(payload_obj)
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            policy_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            origin_path=row.origin_path,
            ttl_seconds=row.ttl_seconds,
            swr_seconds=row.swr_seconds,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

        metrics = await self._load_recent_metrics(
            session=session,
            tenant_id=tenant_id,
            policy_id=row.id,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_policy(row, edge_latency_ms=elapsed_ms, recent_metrics=metrics)

    async def purge_policy(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
        req: EdgeCachePurgeRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_active_row(
            session=session,
            tenant_id=tenant_id,
            policy_id=policy_id,
        )
        payload_obj = json.loads(row.payload_json)
        policy_surrogates = list(payload_obj.get("surrogate_keys", []))
        target_keys = sorted(
            {
                key.strip()[:128]
                for key in (req.surrogate_keys or policy_surrogates)
                if key.strip()
            }
        )
        if not target_keys:
            target_keys = [derive_surrogate_key(tenant_id, row.origin_path)]

        now_iso = _utc_now_iso()
        row.status = "PURGED"
        row.version += 1
        row.updated_at = now_iso
        row.audit_checksum = _compute_audit_checksum(
            policy_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            origin_path=row.origin_path,
            ttl_seconds=row.ttl_seconds,
            swr_seconds=row.swr_seconds,
            payload_json=row.payload_json,
        )
        etag_sha256, etag = compute_strong_etag(
            {
                "policy_id": row.id,
                "version": row.version,
                "origin_path": row.origin_path,
                "purged_keys": target_keys,
                "reason": req.reason,
            }
        )

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        purge_metrics: list[RjGammaEdgeCacheMetricF21] = []
        for sk in target_keys:
            metric = RjGammaEdgeCacheMetricF21(
                id=f"ecm_{uuid.uuid4().hex[:20]}",
                policy_id=row.id,
                tenant_id=tenant_id,
                surrogate_key=sk,
                etag_sha256=etag_sha256,
                edge_latency_ms=elapsed_ms,
                cache_status="PURGED",
                created_at=now_iso,
            )
            session.add(metric)
            purge_metrics.append(metric)

        session.add(row)
        await session.commit()
        await session.refresh(row)

        serialized = _serialize_policy(
            row,
            edge_latency_ms=elapsed_ms,
            recent_metrics=purge_metrics,
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "policy_id": row.id,
            "tenant_id": tenant_id,
            "status": row.status,
            "version": row.version,
            "purged_surrogate_keys": target_keys,
            "purged_count": len(target_keys),
            "reason": req.reason,
            "etag_sha256": etag_sha256,
            "etag": etag,
            "edge_latency_ms": elapsed_ms,
            "edge_sla_ok": evaluate_edge_latency_sla(elapsed_ms),
            "policy": serialized,
            "cloudevent": serialized["cloudevent"],
        }

    async def delete_policy(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
    ) -> dict[str, Any]:
        row = await self._get_active_row(
            session=session,
            tenant_id=tenant_id,
            policy_id=policy_id,
        )
        row.status = "DELETED"
        row.version += 1
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            policy_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            origin_path=row.origin_path,
            ttl_seconds=row.ttl_seconds,
            swr_seconds=row.swr_seconds,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()

        metric_count = (
            await session.execute(
                select(func.count(RjGammaEdgeCacheMetricF21.id)).where(
                    RjGammaEdgeCacheMetricF21.policy_id == policy_id,
                    RjGammaEdgeCacheMetricF21.tenant_id == tenant_id,
                )
            )
        ).scalar_one()

        return {
            "schema_version": SCHEMA_VERSION,
            "policy_id": policy_id,
            "status": "DELETED",
            "metrics_preserved": True,
            "metric_count": metric_count,
        }
