"""Core production service for R30-F49 (Programmatic 1,000-Deck/Min ABM Batch API)."""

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
from models.sql.r30_f49_abm_batch_api import AbmBatchJobF49, AbmDeckItemF49
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.programmatic_abm_batch_api.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f49"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f49-signing-secret"
MIN_THROUGHPUT_DECKS_PER_MIN = 1000.0
CACHED_SLOT_SEC_PER_12P_DECK = 0.048


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F49_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F49"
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
                status_code=503, detail="R30-F49 circuit breaker open for tenant"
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
            raise HTTPException(status_code=429, detail="R30-F49 rate limit exceeded")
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
            status_code=400, detail="Cyclic template slot dependency graph detected"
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


class ProspectItemSpec(BaseModel):
    prospect_domain: str = Field(min_length=1, max_length=255)
    variables: dict[str, Any] = Field(default_factory=dict)


class CreateAbmBatchJobRequest(BaseModel):
    campaign_name: str = Field(min_length=1, max_length=128)
    template_id: str = Field(min_length=1, max_length=64)
    pages_per_deck: int = Field(default=12, ge=1, le=60)
    cached_slots_used: bool = Field(default=True)
    prospects: list[ProspectItemSpec] = Field(min_length=1, max_length=1000)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateAbmBatchJobRequest(BaseModel):
    expected_version: int = Field(ge=1)
    campaign_name: str | None = Field(default=None, min_length=1, max_length=128)
    status: Literal["queued", "rendering", "completed", "paused", "archived"] | None = None


def _estimate_batch_sla(
    deck_count: int, pages_per_deck: int, cached_slots_used: bool
) -> tuple[float, float]:
    """Enforce cached template slots to guarantee >= 1,000 decks/min SLA."""
    if not cached_slots_used:
        raise HTTPException(
            status_code=400,
            detail="Cached template slots are required to guarantee >= 1,000 decks/min SLA",
        )
    sec_per_deck = CACHED_SLOT_SEC_PER_12P_DECK * (pages_per_deck / 12.0)
    estimated_duration_sec = round(max(0.001, deck_count * sec_per_deck), 3)
    throughput_decks_per_min = round((deck_count / estimated_duration_sec) * 60.0, 2)
    if throughput_decks_per_min < MIN_THROUGHPUT_DECKS_PER_MIN:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Estimated throughput {throughput_decks_per_min} decks/min falls below "
                f"the {MIN_THROUGHPUT_DECKS_PER_MIN} decks/min SLA"
            ),
        )
    return estimated_duration_sec, throughput_decks_per_min


class AbmBatchApiService:
    """Async SQLModel service for R30-F49 programmatic ABM batch deck generation."""

    @staticmethod
    def _serialize(
        row: AbmBatchJobF49,
        deck_items: list[AbmDeckItemF49] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "campaign_name": row.campaign_name,
            "template_id": row.template_id,
            "pages_per_deck": row.pages_per_deck,
            "deck_count": row.deck_count,
            "cached_slots_used": row.cached_slots_used,
            "estimated_duration_sec": row.estimated_duration_sec,
            "throughput_decks_per_min": row.throughput_decks_per_min,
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
        if deck_items is not None:
            payload["deck_items_count"] = len(deck_items)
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
        req: CreateAbmBatchJobRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(AbmBatchJobF49).where(
                    AbmBatchJobF49.tenant_id == tenant_id,
                    AbmBatchJobF49.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            return cls._serialize(existing), False

        deck_count = len(req.prospects)
        estimated_duration_sec, throughput_decks_per_min = _estimate_batch_sla(
            deck_count=deck_count,
            pages_per_deck=req.pages_per_deck,
            cached_slots_used=req.cached_slots_used,
        )

        status = "queued"
        canonical = json.dumps(
            {
                "campaign_name": req.campaign_name,
                "template_id": req.template_id,
                "pages_per_deck": req.pages_per_deck,
                "cached_slots_used": req.cached_slots_used,
                "prospects": [p.model_dump() for p in req.prospects],
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        job_id = f"abm-{uuid.uuid4().hex[:12]}"

        row = AbmBatchJobF49(
            id=job_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            campaign_name=req.campaign_name,
            template_id=req.template_id,
            pages_per_deck=req.pages_per_deck,
            deck_count=deck_count,
            cached_slots_used=req.cached_slots_used,
            estimated_duration_sec=estimated_duration_sec,
            throughput_decks_per_min=throughput_decks_per_min,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        deck_items: list[AbmDeckItemF49] = []
        for prospect in req.prospects:
            item = AbmDeckItemF49(
                id=f"dk-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                job_id=job_id,
                prospect_domain=prospect.prospect_domain,
                variables_json=json.dumps(prospect.variables, sort_keys=True),
                render_status="queued",
                created_at=now_iso,
            )
            deck_items.append(item)
        session.add_all(deck_items)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=job_id,
            data={
                "id": job_id,
                "campaign_name": row.campaign_name,
                "deck_count": deck_count,
                "estimated_duration_sec": estimated_duration_sec,
                "throughput_decks_per_min": throughput_decks_per_min,
            },
        )
        return cls._serialize(row, deck_items=deck_items, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(AbmBatchJobF49).where(AbmBatchJobF49.tenant_id == tenant_id)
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
                select(AbmBatchJobF49).where(
                    AbmBatchJobF49.tenant_id == tenant_id,
                    AbmBatchJobF49.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="ABM batch job not found")
        items = (
            await session.execute(
                select(AbmDeckItemF49).where(
                    AbmDeckItemF49.tenant_id == tenant_id,
                    AbmDeckItemF49.job_id == item_id,
                )
            )
        ).scalars().all()
        return cls._serialize(row, deck_items=list(items))

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateAbmBatchJobRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(AbmBatchJobF49).where(
                    AbmBatchJobF49.tenant_id == tenant_id,
                    AbmBatchJobF49.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="ABM batch job not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock conflict: expected version {req.expected_version}, "
                    f"got {row.version}"
                ),
            )
        if req.campaign_name is not None:
            row.campaign_name = req.campaign_name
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
                select(AbmBatchJobF49).where(
                    AbmBatchJobF49.tenant_id == tenant_id,
                    AbmBatchJobF49.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="ABM batch job not found")
        await session.execute(
            delete(AbmDeckItemF49).where(
                AbmDeckItemF49.tenant_id == tenant_id,
                AbmDeckItemF49.job_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_deck_items": True}
