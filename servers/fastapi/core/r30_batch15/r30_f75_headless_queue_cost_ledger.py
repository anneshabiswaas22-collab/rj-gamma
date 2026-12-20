"""Core production service for R30-F75 (Headless Generation Queue & Cost Ledger)."""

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
from models.sql.r30_f75_headless_queue_cost_ledger import (
    DeckCostLedgerEntryF75,
    HeadlessQueueJobF75,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.headless_generation_queue_cost_ledger.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f75"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f75-signing-secret"

TIER_UNIT_COST_USD: dict[str, float] = {
    "economy": 0.04,
    "balanced": 0.12,
    "frontier": 0.35,
}


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F75_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F75")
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
            raise HTTPException(status_code=503, detail="R30-F75 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F75 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic headless job dependency DAG detected")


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


class CreateHeadlessJobRequest(BaseModel):
    batch_name: str = Field(min_length=1, max_length=160)
    deck_count: int = Field(ge=1, le=5000)
    model_tier: Literal["economy", "balanced", "frontier"] = "balanced"
    tenant_budget_cap_usd: float = Field(gt=0.0, le=100000.0)
    queue_name: str = Field(default="decks-default", min_length=1, max_length=64)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateHeadlessJobRequest(BaseModel):
    expected_version: int = Field(ge=1)
    status: Literal["queued", "running", "completed", "cancelled"] | None = None
    queue_name: str | None = Field(default=None, min_length=1, max_length=64)


class HeadlessQueueCostLedgerService:
    """Async SQLModel service for R30-F75 Headless Generation Queue & Cost Ledger."""

    @staticmethod
    def _serialize(
        row: HeadlessQueueJobF75,
        ledger_entries: list[DeckCostLedgerEntryF75] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "batch_name": row.batch_name,
            "deck_count": row.deck_count,
            "model_tier": row.model_tier,
            "tenant_budget_cap_usd": row.tenant_budget_cap_usd,
            "estimated_cost_usd": row.estimated_cost_usd,
            "queue_name": row.queue_name,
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
        if ledger_entries is not None:
            payload["ledger_entries"] = [
                {
                    "id": e.id,
                    "model_tier": e.model_tier,
                    "deck_count": e.deck_count,
                    "unit_cost_usd": e.unit_cost_usd,
                    "total_cost_usd": e.total_cost_usd,
                    "ledger_hmac": e.ledger_hmac,
                    "created_at": e.created_at,
                }
                for e in ledger_entries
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
        req: CreateHeadlessJobRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        unit_cost = TIER_UNIT_COST_USD[req.model_tier]
        estimated_cost = round(unit_cost * req.deck_count, 4)
        if estimated_cost > req.tenant_budget_cap_usd:
            raise HTTPException(
                status_code=400,
                detail=f"Estimated batch cost ${estimated_cost:.2f} exceeds tenant budget cap ${req.tenant_budget_cap_usd:.2f}",
            )

        existing = (
            await session.execute(
                select(HeadlessQueueJobF75).where(
                    HeadlessQueueJobF75.tenant_id == tenant_id,
                    HeadlessQueueJobF75.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            entries = list(
                (
                    await session.execute(
                        select(DeckCostLedgerEntryF75).where(
                            DeckCostLedgerEntryF75.tenant_id == tenant_id,
                            DeckCostLedgerEntryF75.job_id == existing.id,
                        )
                    )
                ).scalars().all()
            )
            return cls._serialize(existing, ledger_entries=entries), False

        canonical = json.dumps(
            {
                "batch_name": req.batch_name,
                "deck_count": req.deck_count,
                "model_tier": req.model_tier,
                "estimated_cost_usd": estimated_cost,
                "queue_name": req.queue_name,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "queued"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        job_id = f"hqj-{uuid.uuid4().hex[:12]}"

        row = HeadlessQueueJobF75(
            id=job_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            batch_name=req.batch_name,
            deck_count=req.deck_count,
            model_tier=req.model_tier,
            tenant_budget_cap_usd=req.tenant_budget_cap_usd,
            estimated_cost_usd=estimated_cost,
            queue_name=req.queue_name,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        ledger_hmac = hmac.new(
            _signing_secret(),
            f"{tenant_id}|{job_id}|{req.model_tier}|{req.deck_count}|{estimated_cost:.4f}".encode(),
            hashlib.sha256,
        ).hexdigest()
        ledger_entry = DeckCostLedgerEntryF75(
            id=f"dcl-{uuid.uuid4().hex[:12]}",
            tenant_id=tenant_id,
            job_id=job_id,
            model_tier=req.model_tier,
            deck_count=req.deck_count,
            unit_cost_usd=unit_cost,
            total_cost_usd=estimated_cost,
            ledger_hmac=ledger_hmac,
            created_at=now_iso,
        )
        session.add(ledger_entry)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=job_id,
            data={
                "tenant_id": tenant_id,
                "model_tier": req.model_tier,
                "deck_count": req.deck_count,
                "estimated_cost_usd": estimated_cost,
            },
        )
        return cls._serialize(row, ledger_entries=[ledger_entry], event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(HeadlessQueueJobF75)
                    .where(HeadlessQueueJobF75.tenant_id == tenant_id)
                    .order_by(HeadlessQueueJobF75.created_at.desc())
                )
            ).scalars().all()
        )
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(HeadlessQueueJobF75).where(
                    HeadlessQueueJobF75.tenant_id == tenant_id,
                    HeadlessQueueJobF75.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Headless queue job not found")
        entries = list(
            (
                await session.execute(
                    select(DeckCostLedgerEntryF75).where(
                        DeckCostLedgerEntryF75.tenant_id == tenant_id,
                        DeckCostLedgerEntryF75.job_id == row.id,
                    )
                )
            ).scalars().all()
        )
        return cls._serialize(row, ledger_entries=entries)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateHeadlessJobRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(HeadlessQueueJobF75).where(
                    HeadlessQueueJobF75.tenant_id == tenant_id,
                    HeadlessQueueJobF75.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Headless queue job not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )
        if req.status is not None:
            row.status = req.status
        if req.queue_name is not None:
            row.queue_name = req.queue_name

        canonical = json.dumps(
            {
                "batch_name": row.batch_name,
                "deck_count": row.deck_count,
                "model_tier": row.model_tier,
                "estimated_cost_usd": row.estimated_cost_usd,
                "queue_name": row.queue_name,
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
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(HeadlessQueueJobF75).where(
                    HeadlessQueueJobF75.tenant_id == tenant_id,
                    HeadlessQueueJobF75.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Headless queue job not found")
        await session.execute(
            delete(DeckCostLedgerEntryF75).where(
                DeckCostLedgerEntryF75.tenant_id == tenant_id,
                DeckCostLedgerEntryF75.job_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
