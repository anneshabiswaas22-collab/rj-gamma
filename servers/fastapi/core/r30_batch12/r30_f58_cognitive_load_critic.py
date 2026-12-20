"""Core production service for R30-F58 (AI Cognitive-Load & Visual-Density Critic)."""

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
from models.sql.r30_f58_cognitive_load_critic import (
    CognitiveLoadAuditF58,
    SlideDensityFindingF58,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.ai_cognitive_load_visual_density_critic.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f58"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f58-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F58_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F58"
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
                status_code=503, detail="R30-F58 circuit breaker open for tenant"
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
            raise HTTPException(status_code=429, detail="R30-F58 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic cognitive-load audit DAG detected")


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


def evaluate_slide_density(word_count: int) -> tuple[str, str]:
    """Classify per-slide word count and recommend a layout remix action."""
    if word_count <= 60:
        return "optimal", "keep_current"
    if word_count <= 120:
        return "dense", "trim_or_split"
    return "wall_of_text", "bullet_to_diagram"


def _compute_cognitive_load_score(slides: list[int]) -> tuple[float, float, int, str]:
    if not slides:
        return 0.0, 0.0, 0, "keep_current"
    slide_count = len(slides)
    avg_words = round(sum(slides) / slide_count, 2)
    overloaded = 0
    has_wall = False
    has_dense = False
    for wc in slides:
        grade, _ = evaluate_slide_density(wc)
        if grade == "wall_of_text":
            overloaded += 1
            has_wall = True
        elif grade == "dense":
            overloaded += 1
            has_dense = True

    base_score = (avg_words / 150.0) * 70.0
    overload_penalty = (overloaded / slide_count) * 30.0
    score = round(min(100.0, max(0.0, base_score + overload_penalty)), 2)

    if has_wall:
        remix = "bullet_to_diagram"
    elif has_dense:
        remix = "trim_or_split"
    else:
        remix = "keep_current"
    return avg_words, score, overloaded, remix


class SlideDensityInput(BaseModel):
    slide_index: int = Field(ge=0)
    word_count: int | None = Field(default=None, ge=0)
    text: str | None = None

    def resolved_word_count(self) -> int:
        if self.word_count is not None:
            return self.word_count
        if self.text:
            return len(self.text.split())
        return 0


class CreateCognitiveLoadAuditRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    slides: list[SlideDensityInput] = Field(
        default_factory=lambda: [SlideDensityInput(slide_index=0, word_count=45)]
    )
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateCognitiveLoadAuditRequest(BaseModel):
    expected_version: int = Field(ge=1)
    recommended_layout_remix: str | None = Field(default=None, min_length=1, max_length=64)
    status: Literal["completed", "reviewed", "remixed", "archived"] | None = None


class CognitiveLoadCriticService:
    """Async SQLModel service for R30-F58 AI Cognitive-Load & Visual-Density Critic."""

    @staticmethod
    def _serialize(
        row: CognitiveLoadAuditF58,
        findings: list[SlideDensityFindingF58] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "slide_count": row.slide_count,
            "avg_word_count": row.avg_word_count,
            "cognitive_load_score": row.cognitive_load_score,
            "overloaded_slides_count": row.overloaded_slides_count,
            "recommended_layout_remix": row.recommended_layout_remix,
            "status": row.status,
            "version": row.version,
            "payload_hash": row.payload_hash,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_hmac_checksum(
                row.tenant_id, row.idempotency_key, row.status, row.payload_hash, row.audit_checksum
            ),
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if findings is not None:
            payload["findings"] = [
                {
                    "id": f.id,
                    "slide_index": f.slide_index,
                    "word_count": f.word_count,
                    "density_grade": f.density_grade,
                    "remix_action": f.remix_action,
                    "created_at": f.created_at,
                }
                for f in findings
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
        req: CreateCognitiveLoadAuditRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(CognitiveLoadAuditF58).where(
                    CognitiveLoadAuditF58.tenant_id == tenant_id,
                    CognitiveLoadAuditF58.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing_findings = (
                await session.execute(
                    select(SlideDensityFindingF58).where(
                        SlideDensityFindingF58.tenant_id == tenant_id,
                        SlideDensityFindingF58.audit_id == existing.id,
                    )
                )
            ).scalars().all()
            return cls._serialize(existing, findings=list(existing_findings)), False

        word_counts = [s.resolved_word_count() for s in req.slides]
        avg_words, score, overloaded, remix = _compute_cognitive_load_score(word_counts)
        slide_count = len(req.slides)
        status = "completed"
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "slides": [
                    {"slide_index": s.slide_index, "word_count": wc}
                    for s, wc in zip(req.slides, word_counts, strict=False)
                ],
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        aid = f"aud-{uuid.uuid4().hex[:12]}"

        row = CognitiveLoadAuditF58(
            id=aid,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            slide_count=slide_count,
            avg_word_count=avg_words,
            cognitive_load_score=score,
            overloaded_slides_count=overloaded,
            recommended_layout_remix=remix,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        created_findings: list[SlideDensityFindingF58] = []
        for s, wc in zip(req.slides, word_counts, strict=False):
            grade, action = evaluate_slide_density(wc)
            finding = SlideDensityFindingF58(
                id=f"fnd-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                audit_id=aid,
                slide_index=s.slide_index,
                word_count=wc,
                density_grade=grade,
                remix_action=action,
                created_at=now_iso,
            )
            session.add(finding)
            created_findings.append(finding)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=aid,
            data={
                "id": aid,
                "deck_id": row.deck_id,
                "slide_count": slide_count,
                "avg_word_count": avg_words,
                "cognitive_load_score": score,
                "overloaded_slides_count": overloaded,
                "recommended_layout_remix": remix,
            },
        )
        return cls._serialize(row, findings=created_findings, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(CognitiveLoadAuditF58).where(
                    CognitiveLoadAuditF58.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(CognitiveLoadAuditF58).where(
                    CognitiveLoadAuditF58.tenant_id == tenant_id,
                    CognitiveLoadAuditF58.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Cognitive-load audit not found")
        findings = (
            await session.execute(
                select(SlideDensityFindingF58).where(
                    SlideDensityFindingF58.tenant_id == tenant_id,
                    SlideDensityFindingF58.audit_id == item_id,
                )
            )
        ).scalars().all()
        return cls._serialize(row, findings=list(findings))

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateCognitiveLoadAuditRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(CognitiveLoadAuditF58).where(
                    CognitiveLoadAuditF58.tenant_id == tenant_id,
                    CognitiveLoadAuditF58.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Cognitive-load audit not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock conflict: expected version {req.expected_version}, "
                    f"got {row.version}"
                ),
            )
        if req.recommended_layout_remix is not None:
            row.recommended_layout_remix = req.recommended_layout_remix
        if req.status is not None:
            row.status = req.status
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        row.audit_checksum = compute_hmac_checksum(
            tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        event = build_cloudevent(
            subject=row.id,
            data={"id": row.id, "version": row.version, "status": row.status},
        )
        return cls._serialize(row, event=event)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(CognitiveLoadAuditF58).where(
                    CognitiveLoadAuditF58.tenant_id == tenant_id,
                    CognitiveLoadAuditF58.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Cognitive-load audit not found")
        await session.execute(
            delete(SlideDensityFindingF58).where(
                SlideDensityFindingF58.tenant_id == tenant_id,
                SlideDensityFindingF58.audit_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_findings": True}
