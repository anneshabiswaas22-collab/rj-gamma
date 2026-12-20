"""Core production service for R30-F71 (Slide-Performance & Drop-Off Feedback Loop)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from models.sql.r30_f71_slide_dropoff_feedback import (
    SlideDropoffLoopF71,
    SlideDwellMetricF71,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.slide_performance_drop_off_feedback_loop.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f71"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f71-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F71_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F71"
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_hmac_checksum(
    tenant_id: str, idempotency_key: str, status: str, payload_hash: str
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    tenant_id: str, idempotency_key: str, status: str, payload_hash: str, expected: str
) -> bool:
    computed = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
    return hmac.compare_digest(computed, expected)


class SlidingWindowCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (5 failures within 30 seconds)."""

    def __init__(self, max_failures: int = 5, window_seconds: float = 30.0) -> None:
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        q = self._failures[tenant_id]
        while q and (now - q[0]) > self.window_seconds:
            q.popleft()
        return q

    def check(self, tenant_id: str) -> None:
        if len(self._prune(tenant_id, time.monotonic())) >= self.max_failures:
            raise HTTPException(
                status_code=503, detail="R30-F71 circuit breaker open for tenant"
            )

    def record_failure(self, tenant_id: str) -> None:
        now = time.monotonic()
        q = self._prune(tenant_id, now)
        q.append(now)

    def record_success(self, tenant_id: str) -> None:
        self._failures[tenant_id].clear()


class AdaptiveTokenBucketLimiter:
    """Per-tenant adaptive token-bucket rate limiter."""

    def __init__(self, capacity: float = 30.0, refill_per_sec: float = 15.0) -> None:
        self.capacity = capacity
        self.refill_per_sec = refill_per_sec
        self._state: dict[str, tuple[float, float]] = {}

    def consume(self, tenant_id: str, cost: float = 1.0) -> None:
        now = time.monotonic()
        tokens, last = self._state.get(tenant_id, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.refill_per_sec)
        if tokens < cost:
            self._state[tenant_id] = (tokens, now)
            raise HTTPException(status_code=429, detail="R30-F71 rate limit exceeded")
        self._state[tenant_id] = (tokens - cost, now)


BREAKER = SlidingWindowCircuitBreaker()
LIMITER = AdaptiveTokenBucketLimiter()


def validate_dag_acyclic(nodes: list[str], edges: list[tuple[str, str]]) -> None:
    """Kahn's topological sort cycle validation (raises HTTP 400 on cycles)."""
    in_degree: dict[str, int] = {n: 0 for n in nodes}
    adj: dict[str, list[str]] = defaultdict(list)
    for src, dst in edges:
        if src not in in_degree:
            in_degree[src] = 0
        if dst not in in_degree:
            in_degree[dst] = 0
        adj[src].append(dst)
        in_degree[dst] += 1
    queue = deque([n for n, d in in_degree.items() if d == 0])
    visited = 0
    while queue:
        u = queue.popleft()
        visited += 1
        for v in adj[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                queue.append(v)
    if visited != len(in_degree):
        raise HTTPException(
            status_code=400, detail="Cyclic slide feedback dependency DAG detected"
        )


def build_cloudevent(subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": f"ce-{uuid.uuid4().hex}",
        "source": EVENT_SOURCE,
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _evaluate_slide(
    slide_index: int, dwell_seconds: float, dropoff_pct: float, threshold_pct: float
) -> tuple[bool, str]:
    needs_rewrite = dropoff_pct >= threshold_pct
    if not needs_rewrite:
        return False, "Slide retention meets threshold; no rewrite needed."
    if dropoff_pct >= threshold_pct + 20.0:
        return (
            True,
            f"Slide {slide_index}: severe drop-off ({dropoff_pct:.1f}%); split content, lead with visual headline, and trim text.",
        )
    if dwell_seconds < 5.0:
        return (
            True,
            f"Slide {slide_index}: quick bounce ({dwell_seconds:.1f}s dwell, {dropoff_pct:.1f}% drop-off); strengthen hook and clarity.",
        )
    return (
        True,
        f"Slide {slide_index}: elevated drop-off ({dropoff_pct:.1f}% vs {threshold_pct:.1f}% threshold); condense bullets and add callout.",
    )


class SlideMetricInput(BaseModel):
    slide_index: int = Field(default=0)
    dwell_seconds: float = Field(default=0.0)
    dropoff_pct: float = Field(default=0.0)


class CreateSlideDropoffLoopRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=128)
    dropoff_threshold_pct: float = Field(default=25.0)
    slides: list[SlideMetricInput] = Field(default_factory=list)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateSlideDropoffLoopRequest(BaseModel):
    expected_version: int = Field(ge=1)
    dropoff_threshold_pct: float | None = Field(default=None)
    status: Literal["analyzed", "rewritten", "archived"] | None = None


def _validate_threshold(threshold_pct: float) -> None:
    if threshold_pct < 0.0 or threshold_pct > 100.0:
        raise HTTPException(
            status_code=400, detail="dropoff_threshold_pct must be between 0 and 100"
        )


def _validate_slides(slides: list[SlideMetricInput]) -> None:
    if not slides:
        raise HTTPException(
            status_code=400, detail="slides must contain at least one slide metric"
        )
    for slide in slides:
        if slide.slide_index < 0:
            raise HTTPException(
                status_code=400, detail="slide_index must be non-negative"
            )
        if slide.dwell_seconds < 0.0:
            raise HTTPException(
                status_code=400, detail="dwell_seconds must be non-negative"
            )
        if slide.dropoff_pct < 0.0 or slide.dropoff_pct > 100.0:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid dropoff_pct {slide.dropoff_pct} on slide {slide.slide_index}; must be between 0 and 100",
            )


class SlideDropoffFeedbackService:
    """Async SQLModel service for R30-F71 Slide-Performance & Drop-Off Feedback Loop."""

    @staticmethod
    def _serialize(
        row: SlideDropoffLoopF71,
        metrics: list[SlideDwellMetricF71] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "dropoff_threshold_pct": row.dropoff_threshold_pct,
            "weak_slide_count": row.weak_slide_count,
            "avg_dwell_seconds": row.avg_dwell_seconds,
            "status": row.status,
            "version": row.version,
            "payload_hash": row.payload_hash,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_hmac_checksum(
                row.tenant_id,
                row.idempotency_key,
                row.status,
                row.payload_hash,
                row.audit_checksum,
            ),
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if metrics is not None:
            payload["slides"] = [
                {
                    "id": m.id,
                    "loop_id": m.loop_id,
                    "slide_index": m.slide_index,
                    "dwell_seconds": m.dwell_seconds,
                    "dropoff_pct": m.dropoff_pct,
                    "needs_rewrite": m.needs_rewrite,
                    "rewrite_recommendation": m.rewrite_recommendation,
                    "created_at": m.created_at,
                }
                for m in metrics
            ]
        if event is not None:
            payload["cloudevent"] = event
        return payload

    @classmethod
    async def create(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: CreateSlideDropoffLoopRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        _validate_threshold(req.dropoff_threshold_pct)
        _validate_slides(req.slides)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(SlideDropoffLoopF71).where(
                    SlideDropoffLoopF71.tenant_id == tenant_id,
                    SlideDropoffLoopF71.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            metrics = list(
                (
                    await session.execute(
                        select(SlideDwellMetricF71)
                        .where(
                            SlideDwellMetricF71.tenant_id == tenant_id,
                            SlideDwellMetricF71.loop_id == existing.id,
                        )
                        .order_by(SlideDwellMetricF71.slide_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, metrics=metrics), False

        evaluated: list[tuple[SlideMetricInput, bool, str]] = []
        weak_count = 0
        total_dwell = 0.0
        for slide in sorted(req.slides, key=lambda s: s.slide_index):
            needs_rewrite, recommendation = _evaluate_slide(
                slide.slide_index,
                slide.dwell_seconds,
                slide.dropoff_pct,
                req.dropoff_threshold_pct,
            )
            if needs_rewrite:
                weak_count += 1
            total_dwell += slide.dwell_seconds
            evaluated.append((slide, needs_rewrite, recommendation))

        avg_dwell = round(total_dwell / len(evaluated), 2)
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "dropoff_threshold_pct": req.dropoff_threshold_pct,
                "slides": [
                    {
                        "slide_index": s.slide_index,
                        "dwell_seconds": s.dwell_seconds,
                        "dropoff_pct": s.dropoff_pct,
                        "needs_rewrite": nr,
                    }
                    for s, nr, _ in evaluated
                ],
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "analyzed"
        checksum = compute_hmac_checksum(
            tenant_id, idempotency_key, status, payload_hash
        )
        now_iso = datetime.now(UTC).isoformat()
        loop_id = f"sdm-{uuid.uuid4().hex[:12]}"

        row = SlideDropoffLoopF71(
            id=loop_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            dropoff_threshold_pct=req.dropoff_threshold_pct,
            weak_slide_count=weak_count,
            avg_dwell_seconds=avg_dwell,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        metric_rows: list[SlideDwellMetricF71] = []
        for slide, needs_rewrite, recommendation in evaluated:
            m_row = SlideDwellMetricF71(
                id=f"slm-{uuid.uuid4().hex[:12]}",
                loop_id=loop_id,
                tenant_id=tenant_id,
                slide_index=slide.slide_index,
                dwell_seconds=slide.dwell_seconds,
                dropoff_pct=slide.dropoff_pct,
                needs_rewrite=needs_rewrite,
                rewrite_recommendation=recommendation,
                created_at=now_iso,
            )
            session.add(m_row)
            metric_rows.append(m_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=loop_id,
            data={
                "tenant_id": tenant_id,
                "deck_id": req.deck_id,
                "weak_slide_count": weak_count,
                "avg_dwell_seconds": avg_dwell,
            },
        )
        return cls._serialize(row, metrics=metric_rows, event=event), True

    @classmethod
    async def list_items(
        cls, session: AsyncSession, *, tenant_id: str
    ) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(SlideDropoffLoopF71)
                    .where(SlideDropoffLoopF71.tenant_id == tenant_id)
                    .order_by(SlideDropoffLoopF71.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SlideDropoffLoopF71).where(
                    SlideDropoffLoopF71.tenant_id == tenant_id,
                    SlideDropoffLoopF71.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(
                status_code=404, detail="Slide drop-off feedback loop not found"
            )
        metrics = list(
            (
                await session.execute(
                    select(SlideDwellMetricF71)
                    .where(
                        SlideDwellMetricF71.tenant_id == tenant_id,
                        SlideDwellMetricF71.loop_id == row.id,
                    )
                    .order_by(SlideDwellMetricF71.slide_index.asc())
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, metrics=metrics)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateSlideDropoffLoopRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SlideDropoffLoopF71).where(
                    SlideDropoffLoopF71.tenant_id == tenant_id,
                    SlideDropoffLoopF71.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(
                status_code=404, detail="Slide drop-off feedback loop not found"
            )
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )
        if req.dropoff_threshold_pct is not None:
            _validate_threshold(req.dropoff_threshold_pct)
            row.dropoff_threshold_pct = req.dropoff_threshold_pct
        if req.status is not None:
            row.status = req.status

        metrics = list(
            (
                await session.execute(
                    select(SlideDwellMetricF71)
                    .where(
                        SlideDwellMetricF71.tenant_id == tenant_id,
                        SlideDwellMetricF71.loop_id == row.id,
                    )
                    .order_by(SlideDwellMetricF71.slide_index.asc())
                )
            )
            .scalars()
            .all()
        )
        weak_count = 0
        for m in metrics:
            needs_rewrite, recommendation = _evaluate_slide(
                m.slide_index,
                m.dwell_seconds,
                m.dropoff_pct,
                row.dropoff_threshold_pct,
            )
            m.needs_rewrite = needs_rewrite
            m.rewrite_recommendation = recommendation
            if needs_rewrite:
                weak_count += 1
        row.weak_slide_count = weak_count

        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "dropoff_threshold_pct": row.dropoff_threshold_pct,
                "slides": [
                    {
                        "slide_index": m.slide_index,
                        "dwell_seconds": m.dwell_seconds,
                        "dropoff_pct": m.dropoff_pct,
                        "needs_rewrite": m.needs_rewrite,
                    }
                    for m in metrics
                ],
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.audit_checksum = compute_hmac_checksum(
            row.tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        await session.commit()
        await session.refresh(row)
        return cls._serialize(row, metrics=metrics)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SlideDropoffLoopF71).where(
                    SlideDropoffLoopF71.tenant_id == tenant_id,
                    SlideDropoffLoopF71.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(
                status_code=404, detail="Slide drop-off feedback loop not found"
            )
        await session.execute(
            delete(SlideDwellMetricF71).where(
                SlideDwellMetricF71.tenant_id == tenant_id,
                SlideDwellMetricF71.loop_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
