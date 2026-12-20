"""Core production service for R30-F67 (Live Presenter Mode, Polls & Phone Remote)."""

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
from models.sql.r30_f67_live_presenter_polls import (
    AudiencePollF67,
    PresenterSessionF67,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.live_presenter_mode_polls_phone_remote.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f67"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f67-signing-secret"

SessionStatus = Literal["live", "paused", "ended"]


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F67_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F67"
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


def compute_qr_join_code(tenant_id: str, deck_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(
        f"{tenant_id}|{deck_id}|{idempotency_key}".encode()
    ).hexdigest()
    return f"QR-{digest[:8].upper()}"


def compute_remote_pairing_hmac(
    tenant_id: str, session_id: str, qr_join_code: str
) -> str:
    msg = f"{tenant_id}|{session_id}|{qr_join_code}|remote".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_remote_pairing_hmac(
    tenant_id: str, session_id: str, qr_join_code: str, expected: str
) -> bool:
    computed = compute_remote_pairing_hmac(tenant_id, session_id, qr_join_code)
    return hmac.compare_digest(computed, expected)


def _validate_slide_bounds(current_slide_index: int, total_slides: int) -> None:
    if total_slides < 1 or current_slide_index < 1 or current_slide_index > total_slides:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Slide index out of bounds: current_slide_index={current_slide_index}, "
                f"total_slides={total_slides} (must satisfy 1 <= current_slide_index <= total_slides)"
            ),
        )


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
                status_code=503, detail="R30-F67 circuit breaker open for tenant"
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
            raise HTTPException(status_code=429, detail="R30-F67 rate limit exceeded")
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
            status_code=400, detail="Cyclic presenter cue dependency DAG detected"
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


class CreateAudiencePollRequest(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    options: list[str] = Field(min_length=2, max_length=10)
    is_open: bool = True


class CastVoteRequest(BaseModel):
    option_index: int = Field(ge=0)


class CreatePresenterSessionRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    current_slide_index: int = 1
    total_slides: int = 1
    anon_voting_enabled: bool = True
    polls: list[CreateAudiencePollRequest] = Field(default_factory=list, max_length=20)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdatePresenterSessionRequest(BaseModel):
    expected_version: int = Field(ge=1)
    current_slide_index: int | None = None
    total_slides: int | None = None
    anon_voting_enabled: bool | None = None
    status: SessionStatus | None = None


class LivePresenterPollsService:
    """Async SQLModel service for R30-F67 Live Presenter Mode, Polls & Phone Remote."""

    @staticmethod
    def _serialize_poll(poll: AudiencePollF67) -> dict[str, Any]:
        options = json.loads(poll.options_json)
        counts = json.loads(poll.vote_counts_json)
        return {
            "id": poll.id,
            "session_id": poll.session_id,
            "question": poll.question,
            "options": options,
            "vote_counts": counts,
            "total_votes": sum(counts),
            "is_open": poll.is_open,
            "created_at": poll.created_at,
        }

    @classmethod
    def _serialize(
        cls,
        row: PresenterSessionF67,
        polls: list[AudiencePollF67] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "current_slide_index": row.current_slide_index,
            "total_slides": row.total_slides,
            "qr_join_code": row.qr_join_code,
            "remote_pairing_hmac": row.remote_pairing_hmac,
            "remote_pairing_valid": verify_remote_pairing_hmac(
                row.tenant_id, row.id, row.qr_join_code, row.remote_pairing_hmac
            ),
            "anon_voting_enabled": row.anon_voting_enabled,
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
        if polls is not None:
            payload["polls"] = [cls._serialize_poll(p) for p in polls]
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
        req: CreatePresenterSessionRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        _validate_slide_bounds(req.current_slide_index, req.total_slides)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(PresenterSessionF67).where(
                    PresenterSessionF67.tenant_id == tenant_id,
                    PresenterSessionF67.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            polls = list(
                (
                    await session.execute(
                        select(AudiencePollF67).where(
                            AudiencePollF67.tenant_id == tenant_id,
                            AudiencePollF67.session_id == existing.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, polls=polls), False

        session_id = f"prs-{uuid.uuid4().hex[:12]}"
        qr_join_code = compute_qr_join_code(tenant_id, req.deck_id, idempotency_key)
        remote_pairing_hmac = compute_remote_pairing_hmac(
            tenant_id, session_id, qr_join_code
        )
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "current_slide_index": req.current_slide_index,
                "total_slides": req.total_slides,
                "qr_join_code": qr_join_code,
                "anon_voting_enabled": req.anon_voting_enabled,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "live"
        checksum = compute_hmac_checksum(
            tenant_id, idempotency_key, status, payload_hash
        )
        now_iso = datetime.now(UTC).isoformat()

        row = PresenterSessionF67(
            id=session_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            current_slide_index=req.current_slide_index,
            total_slides=req.total_slides,
            qr_join_code=qr_join_code,
            remote_pairing_hmac=remote_pairing_hmac,
            anon_voting_enabled=req.anon_voting_enabled,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        poll_rows: list[AudiencePollF67] = []
        for poll_req in req.polls:
            poll_row = AudiencePollF67(
                id=f"pol-{uuid.uuid4().hex[:12]}",
                session_id=session_id,
                tenant_id=tenant_id,
                question=poll_req.question,
                options_json=json.dumps(poll_req.options),
                vote_counts_json=json.dumps([0] * len(poll_req.options)),
                is_open=poll_req.is_open,
                created_at=now_iso,
            )
            session.add(poll_row)
            poll_rows.append(poll_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=session_id,
            data={
                "tenant_id": tenant_id,
                "deck_id": req.deck_id,
                "qr_join_code": qr_join_code,
                "poll_count": len(poll_rows),
            },
        )
        return cls._serialize(row, polls=poll_rows, event=event), True

    @classmethod
    async def list_items(
        cls, session: AsyncSession, *, tenant_id: str
    ) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(PresenterSessionF67)
                    .where(PresenterSessionF67.tenant_id == tenant_id)
                    .order_by(PresenterSessionF67.created_at.desc())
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
                select(PresenterSessionF67).where(
                    PresenterSessionF67.tenant_id == tenant_id,
                    PresenterSessionF67.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Presenter session not found")
        polls = list(
            (
                await session.execute(
                    select(AudiencePollF67).where(
                        AudiencePollF67.tenant_id == tenant_id,
                        AudiencePollF67.session_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, polls=polls)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdatePresenterSessionRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(PresenterSessionF67).where(
                    PresenterSessionF67.tenant_id == tenant_id,
                    PresenterSessionF67.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Presenter session not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock version conflict: expected {req.expected_version}, "
                    f"actual {row.version}"
                ),
            )

        new_total = req.total_slides if req.total_slides is not None else row.total_slides
        new_index = (
            req.current_slide_index
            if req.current_slide_index is not None
            else row.current_slide_index
        )
        _validate_slide_bounds(new_index, new_total)

        row.total_slides = new_total
        row.current_slide_index = new_index
        if req.anon_voting_enabled is not None:
            row.anon_voting_enabled = req.anon_voting_enabled
        if req.status is not None:
            row.status = req.status

        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "current_slide_index": row.current_slide_index,
                "total_slides": row.total_slides,
                "qr_join_code": row.qr_join_code,
                "anon_voting_enabled": row.anon_voting_enabled,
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
        return cls._serialize(row)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(PresenterSessionF67).where(
                    PresenterSessionF67.tenant_id == tenant_id,
                    PresenterSessionF67.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Presenter session not found")
        await session.execute(
            delete(AudiencePollF67).where(
                AudiencePollF67.tenant_id == tenant_id,
                AudiencePollF67.session_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}

    @classmethod
    async def create_poll(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        session_id: str,
        req: CreateAudiencePollRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        parent = (
            await session.execute(
                select(PresenterSessionF67).where(
                    PresenterSessionF67.tenant_id == tenant_id,
                    PresenterSessionF67.id == session_id,
                )
            )
        ).scalar_one_or_none()
        if not parent:
            raise HTTPException(status_code=404, detail="Presenter session not found")

        poll = AudiencePollF67(
            id=f"pol-{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            tenant_id=tenant_id,
            question=req.question,
            options_json=json.dumps(req.options),
            vote_counts_json=json.dumps([0] * len(req.options)),
            is_open=req.is_open,
            created_at=datetime.now(UTC).isoformat(),
        )
        session.add(poll)
        await session.commit()
        await session.refresh(poll)
        return cls._serialize_poll(poll)

    @classmethod
    async def cast_vote(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        session_id: str,
        poll_id: str,
        req: CastVoteRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        parent = (
            await session.execute(
                select(PresenterSessionF67).where(
                    PresenterSessionF67.tenant_id == tenant_id,
                    PresenterSessionF67.id == session_id,
                )
            )
        ).scalar_one_or_none()
        if not parent:
            raise HTTPException(status_code=404, detail="Presenter session not found")
        if not parent.anon_voting_enabled:
            raise HTTPException(
                status_code=403, detail="Anonymous voting is disabled for this session"
            )

        poll = (
            await session.execute(
                select(AudiencePollF67).where(
                    AudiencePollF67.tenant_id == tenant_id,
                    AudiencePollF67.session_id == session_id,
                    AudiencePollF67.id == poll_id,
                )
            )
        ).scalar_one_or_none()
        if not poll:
            raise HTTPException(status_code=404, detail="Audience poll not found")
        if not poll.is_open:
            raise HTTPException(status_code=400, detail="Audience poll is closed")

        options = json.loads(poll.options_json)
        counts = json.loads(poll.vote_counts_json)
        if req.option_index >= len(options):
            raise HTTPException(status_code=400, detail="Invalid poll option index")

        counts[req.option_index] += 1
        poll.vote_counts_json = json.dumps(counts)
        await session.commit()
        await session.refresh(poll)
        return cls._serialize_poll(poll)
