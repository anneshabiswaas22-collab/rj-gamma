"""Core production service for R30-F56 (Slide-Level Branching & Visual Diff History)."""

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
from models.sql.r30_f56_slide_branch_diff import (
    SlideBranchF56,
    SlideDiffEntryF56,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.slide_level_branching_visual_diff_history.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f56"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f56-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F56_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F56")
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


def compute_snapshot_hash(ast_payload: dict[str, Any] | list[Any]) -> str:
    canonical = json.dumps(ast_payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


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
            raise HTTPException(status_code=503, detail="R30-F56 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F56 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic slide branch DAG detected")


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


class SlideDiffSpec(BaseModel):
    slide_index: int = Field(ge=0)
    change_type: Literal["added", "modified", "deleted"] = "modified"
    ast_patch: dict[str, Any] = Field(default_factory=dict)


class CreateSlideBranchRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    branch_name: str = Field(min_length=1, max_length=128)
    base_ast: dict[str, Any] = Field(default_factory=dict)
    head_ast: dict[str, Any] = Field(default_factory=dict)
    diff_entries: list[SlideDiffSpec] = Field(default_factory=list)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateSlideBranchRequest(BaseModel):
    expected_version: int = Field(ge=1)
    branch_name: str | None = Field(default=None, min_length=1, max_length=128)
    status: Literal["open", "merged", "reverted", "archived"] | None = None


class SlideBranchDiffService:
    """Async SQLModel service for R30-F56 Slide-Level Branching & Visual Diff History."""

    @staticmethod
    def _serialize(
        row: SlideBranchF56,
        diff_entries: list[SlideDiffEntryF56] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "branch_name": row.branch_name,
            "base_snapshot_hash": row.base_snapshot_hash,
            "head_snapshot_hash": row.head_snapshot_hash,
            "changed_slides_count": row.changed_slides_count,
            "diff_summary": json.loads(row.diff_summary_json or "{}"),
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
        if diff_entries is not None:
            payload["diff_entries"] = [
                {
                    "id": entry.id,
                    "slide_index": entry.slide_index,
                    "change_type": entry.change_type,
                    "ast_patch": json.loads(entry.ast_patch_json or "{}"),
                    "created_at": entry.created_at,
                }
                for entry in diff_entries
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
        req: CreateSlideBranchRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(SlideBranchF56).where(
                    SlideBranchF56.tenant_id == tenant_id,
                    SlideBranchF56.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            entries = (
                await session.execute(
                    select(SlideDiffEntryF56).where(
                        SlideDiffEntryF56.tenant_id == tenant_id,
                        SlideDiffEntryF56.branch_id == existing.id,
                    )
                )
            ).scalars().all()
            return cls._serialize(existing, diff_entries=list(entries)), False

        base_hash = compute_snapshot_hash(req.base_ast)
        head_hash = compute_snapshot_hash(req.head_ast)
        counts = {"added": 0, "modified": 0, "deleted": 0}
        for spec in req.diff_entries:
            counts[spec.change_type] += 1
        changed_count = len(req.diff_entries)
        diff_summary = {
            "total_changes": changed_count,
            "counts": counts,
            "immutable_base_head_diff": base_hash != head_hash,
        }
        status = "open"
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "branch_name": req.branch_name,
                "base_snapshot_hash": base_hash,
                "head_snapshot_hash": head_hash,
                "diff_entries": [d.model_dump() for d in req.diff_entries],
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        branch_id = f"brn-{uuid.uuid4().hex[:12]}"

        row = SlideBranchF56(
            id=branch_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            branch_name=req.branch_name,
            base_snapshot_hash=base_hash,
            head_snapshot_hash=head_hash,
            changed_slides_count=changed_count,
            diff_summary_json=json.dumps(diff_summary, sort_keys=True),
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        created_entries: list[SlideDiffEntryF56] = []
        for spec in req.diff_entries:
            entry = SlideDiffEntryF56(
                id=f"dif-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                branch_id=branch_id,
                slide_index=spec.slide_index,
                change_type=spec.change_type,
                ast_patch_json=json.dumps(spec.ast_patch, sort_keys=True),
                created_at=now_iso,
            )
            session.add(entry)
            created_entries.append(entry)
        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=branch_id,
            data={
                "id": branch_id,
                "deck_id": row.deck_id,
                "branch_name": row.branch_name,
                "changed_slides_count": changed_count,
                "base_snapshot_hash": base_hash,
                "head_snapshot_hash": head_hash,
            },
        )
        return cls._serialize(row, diff_entries=created_entries, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(SlideBranchF56).where(SlideBranchF56.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SlideBranchF56).where(
                    SlideBranchF56.tenant_id == tenant_id,
                    SlideBranchF56.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Slide branch not found")
        entries = (
            await session.execute(
                select(SlideDiffEntryF56).where(
                    SlideDiffEntryF56.tenant_id == tenant_id,
                    SlideDiffEntryF56.branch_id == item_id,
                )
            )
        ).scalars().all()
        return cls._serialize(row, diff_entries=list(entries))

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateSlideBranchRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SlideBranchF56).where(
                    SlideBranchF56.tenant_id == tenant_id,
                    SlideBranchF56.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Slide branch not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock conflict: expected version {req.expected_version}, got {row.version}",
            )
        if req.branch_name is not None:
            row.branch_name = req.branch_name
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
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SlideBranchF56).where(
                    SlideBranchF56.tenant_id == tenant_id,
                    SlideBranchF56.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Slide branch not found")
        await session.execute(
            delete(SlideDiffEntryF56).where(
                SlideDiffEntryF56.tenant_id == tenant_id,
                SlideDiffEntryF56.branch_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_diff_entries": True}
