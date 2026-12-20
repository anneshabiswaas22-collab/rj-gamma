"""Layer 2 production domain logic for R30-F06 (R02 Narrated Async Video Pitch Export).

Implements:
- Cost-based query planner with predicate pushdown, R22 pre-filter bitmap
  intersection, and multi-signal Reciprocal Rank Fusion (RRF) for narrated
  segment retrieval and ordering.
- HMAC-SHA256 tamper-evident audit checksums using validated environment secrets.
- CloudEvents 1.0 structured event envelopes.
- Per-tenant degraded-mode isolation and sliding-window circuit breaker.
- Idempotent create/replay/conflict (201/200/409), optimistic locking (409),
  and tenant-scoped cascading delete.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f06_video_pitch import RjGammaCoreF06Segment, RjGammaCoreF06State
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlmodel import SQLModel

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION: Literal["internal.core.v1"] = "internal.core.v1"
EVENT_TYPE: Literal["com.atelier.r30.r02_narrated_async_video_pitch_export.v1"] = (
    "com.atelier.r30.r02_narrated_async_video_pitch_export.v1"
)
ROUTE_PREFIX = "/rj_gamma/r02-narrated-async-video-pitch-export"
GENESIS_CHECKSUM = "0" * 64

ExportStatus = Literal[
    "QUEUED",
    "RENDERING",
    "READY",
    "PUBLISHED",
    "FAILED",
    "DEGRADED_FALLBACK",
]


class F06DomainError(Exception):
    """Structured domain error for R30-F06."""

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


def _seal_secret() -> bytes:
    return get_validated_signing_secret(
        "RJ_GAMMA_F06_SEAL_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "AUTH_SECRET_KEY",
    )


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_request_hash(payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hash of a canonical request payload."""
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def compute_export_hmac_checksum(
    *,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    version: int,
    payload: dict[str, Any],
) -> str:
    """Compute an HMAC-SHA256 tamper-evident audit checksum for an export state."""
    msg = (
        f"{previous_checksum}|{tenant_id}|{idempotency_key}|{status}|{version}|"
        f"{_canonical_json(payload)}"
    ).encode()
    return hmac.new(_seal_secret(), msg, hashlib.sha256).hexdigest()


def verify_export_hmac_checksum(
    *,
    expected_checksum: str,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    version: int,
    payload: dict[str, Any],
) -> bool:
    """Constant-time verification of an export HMAC-SHA256 audit checksum."""
    computed = compute_export_hmac_checksum(
        previous_checksum=previous_checksum,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        status=status,
        version=version,
        payload=payload,
    )
    return hmac.compare_digest(computed, expected_checksum)


def compute_segment_hmac_checksum(
    *,
    export_id: str,
    tenant_id: str,
    segment_index: int,
    title: str,
    script_text: str,
    duration_ms: int,
    tags: list[str],
    rrf_score: float,
) -> str:
    """Compute an HMAC-SHA256 checksum for an individual narrated segment row."""
    body = {
        "export_id": export_id,
        "tenant_id": tenant_id,
        "segment_index": segment_index,
        "title": title,
        "script_text": script_text,
        "duration_ms": duration_ms,
        "tags": tags,
        "rrf_score": round(rrf_score, 6),
    }
    return hmac.new(_seal_secret(), _canonical_json(body).encode("utf-8"), hashlib.sha256).hexdigest()


class NarratedSegmentInput(BaseModel):
    """Input descriptor for a candidate narrated video pitch segment."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    script_text: str = Field(min_length=1, max_length=4000)
    duration_ms: int = Field(ge=250, le=600_000)
    tags: list[str] = Field(default_factory=list, max_length=24)
    semantic_score: float = Field(default=0.5, ge=0.0, le=1.0)
    lexical_score: float = Field(default=0.5, ge=0.0, le=1.0)
    engagement_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    audience: str | None = Field(default=None, max_length=64)

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in value:
            tag = raw.strip().lower()
            if tag and tag not in seen:
                seen.add(tag)
                cleaned.append(tag)
        return cleaned

    @field_validator("audience")
    @classmethod
    def _normalize_audience(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        return cleaned or None


class SegmentFilterPredicate(BaseModel):
    """Predicate pushdown filters evaluated via R22 pre-filter bitmap intersection."""

    model_config = ConfigDict(extra="forbid")

    required_tags: list[str] = Field(default_factory=list, max_length=16)
    excluded_tags: list[str] = Field(default_factory=list, max_length=16)
    min_duration_ms: int | None = Field(default=None, ge=0, le=600_000)
    max_duration_ms: int | None = Field(default=None, ge=250, le=600_000)
    audience: str | None = Field(default=None, max_length=64)

    @field_validator("required_tags", "excluded_tags")
    @classmethod
    def _normalize_tag_list(cls, value: list[str]) -> list[str]:
        return sorted({t.strip().lower() for t in value if t.strip()})

    @field_validator("audience")
    @classmethod
    def _normalize_audience(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        return cleaned or None

    @model_validator(mode="after")
    def _validate_duration_bounds(self) -> SegmentFilterPredicate:
        if (
            self.min_duration_ms is not None
            and self.max_duration_ms is not None
            and self.min_duration_ms > self.max_duration_ms
        ):
            raise ValueError("min_duration_ms cannot exceed max_duration_ms")
        return self


class VideoPitchExportCreateRequest(BaseModel):
    """Request body for creating a narrated async video pitch export."""

    model_config = ConfigDict(extra="forbid")

    deck_id: str = Field(min_length=1, max_length=128)
    pitch_title: str = Field(min_length=1, max_length=160)
    voice_profile: str = Field(default="studio_neutral", min_length=1, max_length=64)
    resolution: Literal["720p", "1080p", "4k"] = "1080p"
    fps: Literal[24, 30, 60] = 30
    rrf_k: int = Field(default=60, ge=1, le=200)
    max_segments: int = Field(default=12, ge=1, le=64)
    predicates: SegmentFilterPredicate = Field(default_factory=SegmentFilterPredicate)
    segments: list[NarratedSegmentInput] = Field(min_length=1, max_length=128)
    target_status: Literal["QUEUED", "RENDERING", "READY"] = "READY"
    correlation_id: str | None = Field(default=None, max_length=128)


class VideoPitchExportPatchRequest(BaseModel):
    """Optimistically locked partial update request for an existing export."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: ExportStatus | None = None
    pitch_title: str | None = Field(default=None, min_length=1, max_length=160)
    voice_profile: str | None = Field(default=None, min_length=1, max_length=64)
    predicates: SegmentFilterPredicate | None = None
    segments: list[NarratedSegmentInput] | None = Field(default=None, min_length=1, max_length=128)
    reason: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def _require_at_least_one_change(self) -> VideoPitchExportPatchRequest:
        if (
            self.status is None
            and self.pitch_title is None
            and self.voice_profile is None
            and self.predicates is None
            and self.segments is None
        ):
            raise ValueError("At least one updatable field must be provided.")
        return self


@dataclass(frozen=True)
class PlannedSegmentResult:
    """Ranked narrated segment produced by the R22 bitmap + RRF query planner."""

    original_index: int
    segment_index: int
    title: str
    script_text: str
    duration_ms: int
    tags: list[str]
    rrf_score: float


@dataclass(frozen=True)
class QueryPlanTelemetry:
    """Cost-based query planner execution telemetry."""

    strategy: str
    pushdown_applied: bool
    predicate_order: list[str]
    estimated_cost: float
    candidate_count: int
    filtered_count: int
    selected_count: int
    prefilter_bitmap_hex: str
    rrf_k: int
    degraded_mode: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "pushdown_applied": self.pushdown_applied,
            "predicate_order": self.predicate_order,
            "estimated_cost": round(self.estimated_cost, 4),
            "candidate_count": self.candidate_count,
            "filtered_count": self.filtered_count,
            "selected_count": self.selected_count,
            "prefilter_bitmap_hex": self.prefilter_bitmap_hex,
            "rrf_k": self.rrf_k,
            "degraded_mode": self.degraded_mode,
        }


def _bit_count(mask: int) -> int:
    return mask.bit_count()


def _iter_set_bits(mask: int) -> list[int]:
    indices: list[int] = []
    bit = 0
    remaining = mask
    while remaining:
        if remaining & 1:
            indices.append(bit)
        remaining >>= 1
        bit += 1
    return indices


def plan_and_rank_narrated_segments(
    *,
    segments: list[NarratedSegmentInput],
    predicates: SegmentFilterPredicate,
    rrf_k: int,
    max_segments: int,
    degraded: bool = False,
) -> tuple[list[PlannedSegmentResult], QueryPlanTelemetry]:
    """Cost-based query planner with predicate pushdown, R22 bitmap intersection, and RRF.

    Steps:
    1. Build inverted R22 bitmaps for tags, audience, and duration bounds.
    2. Estimate selectivity of each predicate and push down the most selective
       predicates first (ascending popcount) so bitmap intersection short-circuits early.
    3. Compute multi-signal Reciprocal Rank Fusion (semantic, lexical, engagement)
       over the surviving candidate bitmap (or fast degraded fallback when degraded=True).
    """
    n = len(segments)
    universe_mask = (1 << n) - 1

    # Build inverted bitmaps
    tag_bitmaps: dict[str, int] = {}
    audience_bitmaps: dict[str, int] = {}
    for idx, seg in enumerate(segments):
        bit = 1 << idx
        for tag in seg.tags:
            tag_bitmaps[tag] = tag_bitmaps.get(tag, 0) | bit
        if seg.audience is not None:
            audience_bitmaps[seg.audience] = audience_bitmaps.get(seg.audience, 0) | bit

    # Compile predicate bitmaps with selectivity estimates for cost-based pushdown
    predicate_plans: list[tuple[int, str, int]] = []

    for req_tag in predicates.required_tags:
        mask = tag_bitmaps.get(req_tag, 0)
        predicate_plans.append((_bit_count(mask), f"tag_in:{req_tag}", mask))

    for exc_tag in predicates.excluded_tags:
        mask = universe_mask ^ tag_bitmaps.get(exc_tag, 0)
        predicate_plans.append((_bit_count(mask), f"tag_not_in:{exc_tag}", mask))

    if predicates.audience is not None:
        mask = audience_bitmaps.get(predicates.audience, 0)
        predicate_plans.append((_bit_count(mask), f"audience_eq:{predicates.audience}", mask))

    if predicates.min_duration_ms is not None:
        mask = 0
        for idx, seg in enumerate(segments):
            if seg.duration_ms >= predicates.min_duration_ms:
                mask |= 1 << idx
        predicate_plans.append((_bit_count(mask), f"duration_gte:{predicates.min_duration_ms}", mask))

    if predicates.max_duration_ms is not None:
        mask = 0
        for idx, seg in enumerate(segments):
            if seg.duration_ms <= predicates.max_duration_ms:
                mask |= 1 << idx
        predicate_plans.append((_bit_count(mask), f"duration_lte:{predicates.max_duration_ms}", mask))

    # Cost-based predicate pushdown: execute most selective predicates first
    predicate_plans.sort(key=lambda item: (item[0], item[1]))

    active_bitmap = universe_mask
    executed_order: list[str] = []
    bitmap_ops_cost = 0.0
    for _sel, label, mask in predicate_plans:
        executed_order.append(label)
        active_bitmap &= mask
        bitmap_ops_cost += 0.15
        if active_bitmap == 0:
            break

    surviving_indices = _iter_set_bits(active_bitmap)
    if not surviving_indices:
        raise F06DomainError(
            "R30_NO_MATCHING_SEGMENTS",
            "No narrated segments matched the requested predicate filters.",
            400,
            {"predicate_order": executed_order, "candidate_count": n},
        )

    pushdown_applied = bool(predicate_plans)
    selectivity_ratio = len(surviving_indices) / max(n, 1)

    if degraded:
        strategy = "DEGRADED_BITMAP_FAST_PATH"
        selected_indices = surviving_indices[:max_segments]
        ranked_results = [
            PlannedSegmentResult(
                original_index=orig_idx,
                segment_index=pos,
                title=segments[orig_idx].title,
                script_text=segments[orig_idx].script_text,
                duration_ms=segments[orig_idx].duration_ms,
                tags=list(segments[orig_idx].tags),
                rrf_score=round(1.0 / (rrf_k + pos + 1), 6),
            )
            for pos, orig_idx in enumerate(selected_indices)
        ]
        estimated_cost = round(bitmap_ops_cost + len(selected_indices) * 0.25, 4)
    else:
        strategy = (
            "BITMAP_PUSHDOWN_RRF_SCAN"
            if pushdown_applied and selectivity_ratio < 0.85
            else "SEQUENTIAL_RRF_SCAN"
        )
        # Multi-signal Reciprocal Rank Fusion over surviving candidates
        sem_order = sorted(
            surviving_indices,
            key=lambda i: (-segments[i].semantic_score, i),
        )
        lex_order = sorted(
            surviving_indices,
            key=lambda i: (-segments[i].lexical_score, i),
        )
        eng_order = sorted(
            surviving_indices,
            key=lambda i: (-segments[i].engagement_weight, i),
        )

        sem_rank = {idx: rank for rank, idx in enumerate(sem_order, start=1)}
        lex_rank = {idx: rank for rank, idx in enumerate(lex_order, start=1)}
        eng_rank = {idx: rank for rank, idx in enumerate(eng_order, start=1)}

        scored: list[tuple[float, int]] = []
        for idx in surviving_indices:
            score = (
                1.0 / (rrf_k + sem_rank[idx])
                + 1.0 / (rrf_k + lex_rank[idx])
                + 1.0 / (rrf_k + eng_rank[idx])
            )
            scored.append((round(score, 6), idx))

        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        top_scored = scored[:max_segments]

        ranked_results = [
            PlannedSegmentResult(
                original_index=orig_idx,
                segment_index=pos,
                title=segments[orig_idx].title,
                script_text=segments[orig_idx].script_text,
                duration_ms=segments[orig_idx].duration_ms,
                tags=list(segments[orig_idx].tags),
                rrf_score=score,
            )
            for pos, (score, orig_idx) in enumerate(top_scored)
        ]
        estimated_cost = round(bitmap_ops_cost + len(surviving_indices) * 1.15, 4)

    telemetry = QueryPlanTelemetry(
        strategy=strategy,
        pushdown_applied=pushdown_applied,
        predicate_order=executed_order,
        estimated_cost=estimated_cost,
        candidate_count=n,
        filtered_count=len(surviving_indices),
        selected_count=len(ranked_results),
        prefilter_bitmap_hex=hex(active_bitmap),
        rrf_k=rrf_k,
        degraded_mode=degraded,
    )
    return ranked_results, telemetry


class NarratedVideoPitchService:
    """Tenant-isolated production service for R30-F06 narrated async video pitch exports."""

    def __init__(self) -> None:
        self._degraded_tenants: set[str] = set()
        self._lock = threading.Lock()
        self._circuit_breaker = TenantSlidingWindowCircuitBreaker(
            failure_threshold=5,
            window_seconds=30.0,
        )

    def set_tenant_degraded(self, tenant_id: str, degraded: bool) -> None:
        with self._lock:
            if degraded:
                self._degraded_tenants.add(tenant_id)
            else:
                self._degraded_tenants.discard(tenant_id)

    def is_tenant_degraded(self, tenant_id: str) -> bool:
        with self._lock:
            manual = tenant_id in self._degraded_tenants
        return manual or self._circuit_breaker.is_open(tenant_id)

    def record_tenant_failure(self, tenant_id: str) -> bool:
        return self._circuit_breaker.record_failure(tenant_id)

    def reset_tenant_controls(self, tenant_id: str | None = None) -> None:
        with self._lock:
            if tenant_id is None:
                self._degraded_tenants.clear()
            else:
                self._degraded_tenants.discard(tenant_id)
        self._circuit_breaker.reset(tenant_id)

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: VideoPitchExportCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        req_dict = req.model_dump(mode="json")
        request_hash = compute_request_hash(req_dict)

        existing = (
            await session.execute(
                select(RjGammaCoreF06State).where(
                    RjGammaCoreF06State.tenant_id == tenant_id,
                    RjGammaCoreF06State.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()

        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, request_hash):
                raise F06DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with a conflicting request payload.",
                    409,
                )
            seg_rows = await self._load_segments(session, tenant_id=tenant_id, export_id=existing.id)
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return self._serialize(existing, seg_rows, latency_ms=latency_ms), False

        degraded = force_degraded or self.is_tenant_degraded(tenant_id)
        ranked_segments, telemetry = plan_and_rank_narrated_segments(
            segments=req.segments,
            predicates=req.predicates,
            rrf_k=req.rrf_k,
            max_segments=req.max_segments,
            degraded=degraded,
        )

        final_status: ExportStatus = "DEGRADED_FALLBACK" if degraded else req.target_status
        now = datetime.now(UTC).isoformat()
        export_id = f"f06_{uuid.uuid4().hex[:16]}"
        total_duration_ms = sum(seg.duration_ms for seg in ranked_segments)

        payload_doc: dict[str, Any] = {
            "deck_id": req.deck_id,
            "pitch_title": req.pitch_title,
            "voice_profile": req.voice_profile,
            "resolution": req.resolution,
            "fps": req.fps,
            "rrf_k": req.rrf_k,
            "max_segments": req.max_segments,
            "predicates": req.predicates.model_dump(mode="json"),
            "correlation_id": req.correlation_id,
            "degraded_fallback_used": degraded,
            "total_duration_ms": total_duration_ms,
            "estimated_render_seconds": round(total_duration_ms / 1000.0 * (0.25 if degraded else 0.45), 2),
            "query_plan": telemetry.to_dict(),
            "previous_checksum": GENESIS_CHECKSUM,
        }

        audit_checksum = compute_export_hmac_checksum(
            previous_checksum=GENESIS_CHECKSUM,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=final_status,
            version=1,
            payload=payload_doc,
        )

        state_row = RjGammaCoreF06State(
            id=export_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status=final_status,
            version=1,
            payload_json=_canonical_json(payload_doc),
            audit_checksum=audit_checksum,
            created_at=now,
            updated_at=now,
        )

        segment_rows: list[RjGammaCoreF06Segment] = []
        for seg in ranked_segments:
            seg_checksum = compute_segment_hmac_checksum(
                export_id=export_id,
                tenant_id=tenant_id,
                segment_index=seg.segment_index,
                title=seg.title,
                script_text=seg.script_text,
                duration_ms=seg.duration_ms,
                tags=seg.tags,
                rrf_score=seg.rrf_score,
            )
            seg_row = RjGammaCoreF06Segment(
                id=f"seg_{uuid.uuid4().hex[:16]}",
                export_id=export_id,
                tenant_id=tenant_id,
                segment_index=seg.segment_index,
                title=seg.title,
                script_text=seg.script_text,
                duration_ms=seg.duration_ms,
                tags_json=_canonical_json(seg.tags),
                rrf_score=seg.rrf_score,
                checksum=seg_checksum,
                created_at=now,
            )
            segment_rows.append(seg_row)

        session.add(state_row)
        for seg_row in segment_rows:
            session.add(seg_row)
        await session.commit()
        await session.refresh(state_row)

        if not degraded:
            self._circuit_breaker.record_success(tenant_id)

        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return self._serialize(state_row, segment_rows, latency_ms=latency_ms), True

    async def list_exports(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaCoreF06State)
                .where(RjGammaCoreF06State.tenant_id == tenant_id)
                .order_by(RjGammaCoreF06State.created_at.desc())
            )
        ).scalars().all()

        results: list[dict[str, Any]] = []
        for row in rows:
            seg_rows = await self._load_segments(session, tenant_id=tenant_id, export_id=row.id)
            results.append(self._serialize(row, seg_rows, latency_ms=0.0))
        return results

    async def get_export(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        export_id: str,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_state_row(session, tenant_id=tenant_id, export_id=export_id)
        seg_rows = await self._load_segments(session, tenant_id=tenant_id, export_id=export_id)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return self._serialize(row, seg_rows, latency_ms=latency_ms)

    async def patch_export(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        export_id: str,
        req: VideoPitchExportPatchRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_state_row(session, tenant_id=tenant_id, export_id=export_id)
        if row.version != req.expected_version:
            raise F06DomainError(
                "R30_VERSION_CONFLICT",
                f"Optimistic lock conflict: expected version {req.expected_version}, current is {row.version}.",
                409,
                {"expected_version": req.expected_version, "current_version": row.version},
            )

        payload_doc = json.loads(row.payload_json)
        previous_checksum = row.audit_checksum
        now = datetime.now(UTC).isoformat()

        if req.pitch_title is not None:
            payload_doc["pitch_title"] = req.pitch_title
        if req.voice_profile is not None:
            payload_doc["voice_profile"] = req.voice_profile
        if req.reason is not None:
            payload_doc["last_update_reason"] = req.reason

        if req.segments is not None or req.predicates is not None:
            active_predicates = (
                req.predicates
                if req.predicates is not None
                else SegmentFilterPredicate.model_validate(payload_doc["predicates"])
            )
            if req.segments is not None:
                candidate_segments = req.segments
            else:
                existing_segs = await self._load_segments(session, tenant_id=tenant_id, export_id=export_id)
                candidate_segments = [
                    NarratedSegmentInput(
                        title=s.title,
                        script_text=s.script_text,
                        duration_ms=s.duration_ms,
                        tags=json.loads(s.tags_json),
                    )
                    for s in existing_segs
                ]
            degraded = self.is_tenant_degraded(tenant_id)
            ranked_segments, telemetry = plan_and_rank_narrated_segments(
                segments=candidate_segments,
                predicates=active_predicates,
                rrf_k=payload_doc.get("rrf_k", 60),
                max_segments=payload_doc.get("max_segments", 12),
                degraded=degraded,
            )
            total_duration_ms = sum(seg.duration_ms for seg in ranked_segments)
            payload_doc["predicates"] = active_predicates.model_dump(mode="json")
            payload_doc["total_duration_ms"] = total_duration_ms
            payload_doc["degraded_fallback_used"] = degraded
            payload_doc["estimated_render_seconds"] = round(
                total_duration_ms / 1000.0 * (0.25 if degraded else 0.45),
                2,
            )
            payload_doc["query_plan"] = telemetry.to_dict()

            await session.execute(
                delete(RjGammaCoreF06Segment).where(
                    RjGammaCoreF06Segment.export_id == export_id,
                    RjGammaCoreF06Segment.tenant_id == tenant_id,
                )
            )
            new_seg_rows: list[RjGammaCoreF06Segment] = []
            for seg in ranked_segments:
                seg_checksum = compute_segment_hmac_checksum(
                    export_id=export_id,
                    tenant_id=tenant_id,
                    segment_index=seg.segment_index,
                    title=seg.title,
                    script_text=seg.script_text,
                    duration_ms=seg.duration_ms,
                    tags=seg.tags,
                    rrf_score=seg.rrf_score,
                )
                seg_row = RjGammaCoreF06Segment(
                    id=f"seg_{uuid.uuid4().hex[:16]}",
                    export_id=export_id,
                    tenant_id=tenant_id,
                    segment_index=seg.segment_index,
                    title=seg.title,
                    script_text=seg.script_text,
                    duration_ms=seg.duration_ms,
                    tags_json=_canonical_json(seg.tags),
                    rrf_score=seg.rrf_score,
                    checksum=seg_checksum,
                    created_at=now,
                )
                new_seg_rows.append(seg_row)
                session.add(seg_row)
        else:
            new_seg_rows = await self._load_segments(session, tenant_id=tenant_id, export_id=export_id)

        new_status = req.status if req.status is not None else row.status
        new_version = row.version + 1
        payload_doc["previous_checksum"] = previous_checksum

        new_checksum = compute_export_hmac_checksum(
            previous_checksum=previous_checksum,
            tenant_id=tenant_id,
            idempotency_key=row.idempotency_key,
            status=new_status,
            version=new_version,
            payload=payload_doc,
        )

        row.status = new_status
        row.version = new_version
        row.payload_json = _canonical_json(payload_doc)
        row.audit_checksum = new_checksum
        row.updated_at = now
        session.add(row)
        await session.commit()
        await session.refresh(row)

        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return self._serialize(row, new_seg_rows, latency_ms=latency_ms)

    async def delete_export_cascading(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        export_id: str,
    ) -> dict[str, Any]:
        row = await self._get_state_row(session, tenant_id=tenant_id, export_id=export_id)
        seg_rows = await self._load_segments(session, tenant_id=tenant_id, export_id=export_id)
        deleted_segments = len(seg_rows)

        await session.execute(
            delete(RjGammaCoreF06Segment).where(
                RjGammaCoreF06Segment.export_id == export_id,
                RjGammaCoreF06Segment.tenant_id == tenant_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "deleted": True,
            "export_id": export_id,
            "tenant_id": tenant_id,
            "deleted_segments": deleted_segments,
        }

    async def build_stream_events(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        export_id: str,
    ) -> list[dict[str, Any]]:
        """Build CloudEvents 1.0 SSE events for the export state and its narrated segments."""
        export_data = await self.get_export(session=session, tenant_id=tenant_id, export_id=export_id)
        source = f"{ROUTE_PREFIX}/{export_id}"

        events: list[dict[str, Any]] = [
            build_cloudevent(
                event_type=EVENT_TYPE,
                source=source,
                subject=f"export/{export_id}",
                tenant_id=tenant_id,
                event_id=f"{export_id}:v{export_data['version']}:state",
                data={
                    "schema_version": SCHEMA_VERSION,
                    "phase": "export_state",
                    "export_id": export_id,
                    "status": export_data["status"],
                    "version": export_data["version"],
                    "audit_checksum": export_data["audit_checksum"],
                    "query_plan": export_data["query_plan"],
                    "total_duration_ms": export_data["total_duration_ms"],
                },
            )
        ]

        for seg in export_data["segments"]:
            events.append(
                build_cloudevent(
                    event_type=EVENT_TYPE,
                    source=source,
                    subject=f"export/{export_id}/segment/{seg['segment_index']}",
                    tenant_id=tenant_id,
                    event_id=f"{export_id}:v{export_data['version']}:seg:{seg['segment_index']}",
                    data={
                        "schema_version": SCHEMA_VERSION,
                        "phase": "narrated_segment",
                        "export_id": export_id,
                        "segment": seg,
                    },
                )
            )
        return events

    async def _get_state_row(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        export_id: str,
    ) -> RjGammaCoreF06State:
        row = (
            await session.execute(
                select(RjGammaCoreF06State).where(
                    RjGammaCoreF06State.id == export_id,
                    RjGammaCoreF06State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F06DomainError("R30_NOT_FOUND", f"Video pitch export '{export_id}' not found.", 404)
        return row

    @staticmethod
    async def _load_segments(
        session: AsyncSession,
        *,
        tenant_id: str,
        export_id: str,
    ) -> list[RjGammaCoreF06Segment]:
        return list(
            (
                await session.execute(
                    select(RjGammaCoreF06Segment)
                    .where(
                        RjGammaCoreF06Segment.export_id == export_id,
                        RjGammaCoreF06Segment.tenant_id == tenant_id,
                    )
                    .order_by(RjGammaCoreF06Segment.segment_index.asc())
                )
            ).scalars().all()
        )

    @staticmethod
    def _serialize(
        row: RjGammaCoreF06State,
        seg_rows: list[RjGammaCoreF06Segment],
        *,
        latency_ms: float,
    ) -> dict[str, Any]:
        payload_doc = json.loads(row.payload_json)
        segments_payload = [
            {
                "id": seg.id,
                "export_id": seg.export_id,
                "segment_index": seg.segment_index,
                "title": seg.title,
                "script_text": seg.script_text,
                "duration_ms": seg.duration_ms,
                "tags": json.loads(seg.tags_json),
                "rrf_score": round(seg.rrf_score, 6),
                "checksum": seg.checksum,
                "created_at": seg.created_at,
            }
            for seg in seg_rows
        ]
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=f"{ROUTE_PREFIX}/{row.id}",
            subject=f"export/{row.id}",
            tenant_id=row.tenant_id,
            event_id=f"{row.id}:v{row.version}",
            data={
                "export_id": row.id,
                "status": row.status,
                "version": row.version,
                "segment_count": len(segments_payload),
                "audit_checksum": row.audit_checksum,
            },
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "feature_id": "R30-F06",
            "export_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "request_hash": row.request_hash,
            "status": row.status,
            "version": row.version,
            "audit_checksum": row.audit_checksum,
            "previous_checksum": payload_doc.get("previous_checksum", GENESIS_CHECKSUM),
            "deck_id": payload_doc["deck_id"],
            "pitch_title": payload_doc["pitch_title"],
            "voice_profile": payload_doc["voice_profile"],
            "resolution": payload_doc["resolution"],
            "fps": payload_doc["fps"],
            "degraded_fallback_used": bool(payload_doc.get("degraded_fallback_used", False)),
            "total_duration_ms": payload_doc["total_duration_ms"],
            "estimated_render_seconds": payload_doc["estimated_render_seconds"],
            "query_plan": payload_doc["query_plan"],
            "predicates": payload_doc["predicates"],
            "payload": payload_doc,
            "segments": segments_payload,
            "cloudevent": cloudevent,
            "server_latency_ms": round(latency_ms, 3),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }


async def ensure_f06_tables(engine: AsyncEngine) -> None:
    """Create R30-F06 SQLModel tables on the target async engine."""
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
