"""Core production service for R30-F59 (Speaker-Notes, Pacing & Q&A Rehearsal Gen)."""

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
from models.sql.r30_f59_rehearsal_qa_gen import (
    AdversarialQaItemF59,
    RehearsalSessionF59,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.speaker_notes_pacing_qa_rehearsal_gen.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f59"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f59-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F59_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F59")
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_hmac_checksum(tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> str:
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
            raise HTTPException(status_code=503, detail="R30-F59 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F59 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic rehearsal dependency DAG detected")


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


class SlideNoteSpec(BaseModel):
    slide_index: int = Field(ge=0)
    speaker_notes: str = Field(min_length=1, max_length=4000)


class QaItemSpec(BaseModel):
    slide_index: int = Field(default=0, ge=0)
    question_text: str = Field(min_length=1, max_length=512)
    suggested_answer: str = Field(min_length=1, max_length=1024)
    difficulty: Literal["board", "investor", "technical"] = "board"


class CreateRehearsalSessionRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    target_wpm: int = Field(default=135, ge=60, le=260)
    slides: list[SlideNoteSpec] = Field(
        default_factory=lambda: [
            SlideNoteSpec(slide_index=0, speaker_notes="Opening executive thesis and quarterly momentum overview."),
        ]
    )
    qa_items: list[QaItemSpec] | None = None
    private_presenter_view: bool = True
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateRehearsalSessionRequest(BaseModel):
    expected_version: int = Field(ge=1)
    target_wpm: int | None = Field(default=None, ge=60, le=260)
    status: Literal["ready", "rehearsing", "archived"] | None = None


def _build_default_qa_bank(slides: list[SlideNoteSpec]) -> list[QaItemSpec]:
    items: list[QaItemSpec] = []
    difficulties: tuple[Literal["board", "investor", "technical"], ...] = (
        "board",
        "investor",
        "technical",
    )
    for idx, slide in enumerate(slides):
        diff = difficulties[idx % len(difficulties)]
        items.append(
            QaItemSpec(
                slide_index=slide.slide_index,
                question_text=f"Slide {slide.slide_index + 1}: What key assumption or downside risk underpins these claims?",
                suggested_answer=(
                    "Anchor on verified sensitivity bounds, mitigation milestones, and empirical "
                    "baseline metrics from the supporting appendix."
                ),
                difficulty=diff,
            )
        )
    if not items:
        items.append(
            QaItemSpec(
                slide_index=0,
                question_text="What is the primary capital allocation risk over the next 12 months?",
                suggested_answer="Highlight milestone-gated spend controls and downside runway coverage.",
                difficulty="board",
            )
        )
    return items


class RehearsalQaGenService:
    """Async SQLModel service for R30-F59 Speaker-Notes, Pacing & Q&A Rehearsal Gen."""

    @staticmethod
    def _serialize(
        row: RehearsalSessionF59,
        qa_items: list[AdversarialQaItemF59] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "target_wpm": row.target_wpm,
            "total_words": row.total_words,
            "estimated_duration_min": row.estimated_duration_min,
            "adversarial_qa_count": row.adversarial_qa_count,
            "private_presenter_view": row.private_presenter_view,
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
        if qa_items is not None:
            payload["qa_items"] = [
                {
                    "id": q.id,
                    "slide_index": q.slide_index,
                    "question_text": q.question_text,
                    "suggested_answer": q.suggested_answer,
                    "difficulty": q.difficulty,
                    "created_at": q.created_at,
                }
                for q in qa_items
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
        req: CreateRehearsalSessionRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(RehearsalSessionF59).where(
                    RehearsalSessionF59.tenant_id == tenant_id,
                    RehearsalSessionF59.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing_qa = (
                await session.execute(
                    select(AdversarialQaItemF59).where(
                        AdversarialQaItemF59.tenant_id == tenant_id,
                        AdversarialQaItemF59.session_id == existing.id,
                    )
                )
            ).scalars().all()
            return cls._serialize(existing, qa_items=list(existing_qa)), False

        total_words = sum(len(s.speaker_notes.split()) for s in req.slides)
        estimated_duration_min = round(total_words / req.target_wpm, 2)
        qa_specs = req.qa_items if req.qa_items is not None else _build_default_qa_bank(req.slides)
        status = "ready"
        private_view = True

        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "target_wpm": req.target_wpm,
                "slides": [s.model_dump() for s in req.slides],
                "qa_items": [q.model_dump() for q in qa_specs],
                "private_presenter_view": private_view,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        sid = f"reh-{uuid.uuid4().hex[:12]}"

        row = RehearsalSessionF59(
            id=sid,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            target_wpm=req.target_wpm,
            total_words=total_words,
            estimated_duration_min=estimated_duration_min,
            adversarial_qa_count=len(qa_specs),
            private_presenter_view=private_view,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        qa_rows: list[AdversarialQaItemF59] = []
        for q in qa_specs:
            qa_row = AdversarialQaItemF59(
                id=f"qa-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                session_id=sid,
                slide_index=q.slide_index,
                question_text=q.question_text,
                suggested_answer=q.suggested_answer,
                difficulty=q.difficulty,
                created_at=now_iso,
            )
            session.add(qa_row)
            qa_rows.append(qa_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=sid,
            data={
                "id": sid,
                "deck_id": row.deck_id,
                "target_wpm": row.target_wpm,
                "total_words": total_words,
                "estimated_duration_min": estimated_duration_min,
                "adversarial_qa_count": len(qa_rows),
                "private_presenter_view": True,
            },
        )
        return cls._serialize(row, qa_items=qa_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(RehearsalSessionF59).where(RehearsalSessionF59.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(RehearsalSessionF59).where(
                    RehearsalSessionF59.tenant_id == tenant_id,
                    RehearsalSessionF59.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Rehearsal session not found")
        qa_rows = (
            await session.execute(
                select(AdversarialQaItemF59).where(
                    AdversarialQaItemF59.tenant_id == tenant_id,
                    AdversarialQaItemF59.session_id == item_id,
                )
            )
        ).scalars().all()
        return cls._serialize(row, qa_items=list(qa_rows))

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateRehearsalSessionRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(RehearsalSessionF59).where(
                    RehearsalSessionF59.tenant_id == tenant_id,
                    RehearsalSessionF59.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Rehearsal session not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock conflict: expected version {req.expected_version}, got {row.version}",
            )
        if req.target_wpm is not None:
            row.target_wpm = req.target_wpm
            row.estimated_duration_min = round(row.total_words / row.target_wpm, 2)
        if req.status is not None:
            row.status = req.status
        row.private_presenter_view = True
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
            data={
                "id": row.id,
                "version": row.version,
                "status": row.status,
                "target_wpm": row.target_wpm,
                "estimated_duration_min": row.estimated_duration_min,
            },
        )
        return cls._serialize(row, event=event)

    @classmethod
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(RehearsalSessionF59).where(
                    RehearsalSessionF59.tenant_id == tenant_id,
                    RehearsalSessionF59.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Rehearsal session not found")
        await session.execute(
            delete(AdversarialQaItemF59).where(
                AdversarialQaItemF59.tenant_id == tenant_id,
                AdversarialQaItemF59.session_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_qa_items": True}
