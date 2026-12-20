"""Core production service for R30-F77 (MCP Deck-Authoring & Slide-Patch Server)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from models.sql.r30_f77_mcp_slide_patch_server import (
    McpPatchSessionF77,
    McpSlideSnapshotF77,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.mcp_slide_patch_server.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f77"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f77-signing-secret"

ALLOWED_TRANSPORT_MODES: frozenset[str] = frozenset({"stdio", "sse"})
REQUIRED_OAUTH_SCOPE = "deck:write"
ALLOWED_PATCH_OPS: frozenset[str] = frozenset(
    {"replace", "insert", "delete", "reorder", "update_style"}
)
ALLOWED_STATUSES: frozenset[str] = frozenset({"applied", "rolled_back", "active"})


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F77_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F77"
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_sha256_digest(payload: str) -> str:
    return hashlib.sha256(payload.encode()).hexdigest()


def compute_hmac_signature(
    tenant_id: str, idempotency_key: str, status: str, patch_digest_sha256: str
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{patch_digest_sha256}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_signature(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    patch_digest_sha256: str,
    expected: str,
) -> bool:
    computed = compute_hmac_signature(tenant_id, idempotency_key, status, patch_digest_sha256)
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
            raise HTTPException(status_code=503, detail="R30-F77 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F77 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic slide patch dependency DAG detected")


def validate_transport_and_scope(transport_mode: str, oauth_scope: str) -> None:
    """Validate MCP transport mode and required OAuth scope."""
    if transport_mode not in ALLOWED_TRANSPORT_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid transport_mode '{transport_mode}'; allowed: stdio, sse",
        )
    scopes = {s.strip() for s in oauth_scope.replace(",", " ").split() if s.strip()}
    if REQUIRED_OAUTH_SCOPE not in scopes:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required OAuth scope '{REQUIRED_OAUTH_SCOPE}'",
        )


def validate_patch_ops(patch_ops: list[dict[str, Any]]) -> list[int]:
    """Validate surgical slide-patch operations and return sorted affected slide indexes."""
    if not patch_ops:
        return [0]
    slide_indexes: list[int] = []
    for idx, op in enumerate(patch_ops):
        op_name = op.get("op")
        if op_name not in ALLOWED_PATCH_OPS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid patch op at index {idx}: '{op_name}'",
            )
        slide_index = op.get("slide_index", 0)
        if not isinstance(slide_index, int) or slide_index < 0:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid slide_index at index {idx}: must be non-negative int",
            )
        if slide_index not in slide_indexes:
            slide_indexes.append(slide_index)
    return sorted(slide_indexes)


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


async def sse_event_generator(
    tenant_id: str, extra_data: dict[str, Any] | None = None
) -> AsyncIterator[str]:
    payload = {"status": "ready", "feature": "R30-F77", "mcp_slide_patch": True}
    if extra_data:
        payload.update(extra_data)
    event = build_cloudevent(subject=tenant_id, data=payload)
    yield f"event: mcp_slide_patch_server\ndata: {json.dumps(event)}\n\n"


class CreateMcpPatchSessionRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=128)
    transport_mode: str = Field(default="stdio", min_length=1, max_length=16)
    oauth_scope: str = Field(default="deck:read deck:write", min_length=1, max_length=256)
    agent_client_id: str = Field(min_length=1, max_length=128)
    patch_ops: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: float = Field(default=12.5, ge=0.0, le=60000.0)
    status: Literal["applied", "rolled_back", "active"] = "applied"
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateMcpPatchSessionRequest(BaseModel):
    expected_version: int = Field(ge=1)
    status: Literal["applied", "rolled_back", "active"] | None = None
    transport_mode: str | None = Field(default=None, min_length=1, max_length=16)
    oauth_scope: str | None = Field(default=None, min_length=1, max_length=256)
    latency_ms: float | None = Field(default=None, ge=0.0, le=60000.0)


class McpSlidePatchServerService:
    """Async SQLModel service for R30-F77 MCP Deck-Authoring & Slide-Patch Server."""

    @staticmethod
    def _serialize(
        row: McpPatchSessionF77,
        snapshots: list[McpSlideSnapshotF77] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "deck_id": row.deck_id,
            "transport_mode": row.transport_mode,
            "oauth_scope": row.oauth_scope,
            "agent_client_id": row.agent_client_id,
            "patch_ops_count": row.patch_ops_count,
            "latency_ms": row.latency_ms,
            "status": row.status,
            "patch_digest_sha256": row.patch_digest_sha256,
            "signature_hmac": row.signature_hmac,
            "signature_valid": verify_hmac_signature(
                row.tenant_id,
                row.idempotency_key,
                row.status,
                row.patch_digest_sha256,
                row.signature_hmac,
            ),
            "idempotency_key": row.idempotency_key,
            "version": row.version,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if snapshots is not None:
            payload["snapshots"] = [
                {
                    "id": s.id,
                    "session_id": s.session_id,
                    "slide_index": s.slide_index,
                    "snapshot_sha256": s.snapshot_sha256,
                    "is_undo_checkpoint": s.is_undo_checkpoint,
                    "created_at": s.created_at,
                }
                for s in snapshots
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
        req: CreateMcpPatchSessionRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        validate_transport_and_scope(req.transport_mode, req.oauth_scope)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)
        slide_indexes = validate_patch_ops(req.patch_ops)

        existing = (
            await session.execute(
                select(McpPatchSessionF77).where(
                    McpPatchSessionF77.tenant_id == tenant_id,
                    McpPatchSessionF77.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            snaps = list(
                (
                    await session.execute(
                        select(McpSlideSnapshotF77).where(
                            McpSlideSnapshotF77.tenant_id == tenant_id,
                            McpSlideSnapshotF77.session_id == existing.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, snapshots=snaps), False

        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "transport_mode": req.transport_mode,
                "oauth_scope": req.oauth_scope,
                "agent_client_id": req.agent_client_id,
                "patch_ops": req.patch_ops,
                "actor_id": actor_id,
            },
            sort_keys=True,
        )
        patch_digest = compute_sha256_digest(canonical)
        signature = compute_hmac_signature(tenant_id, idempotency_key, req.status, patch_digest)
        now_iso = datetime.now(UTC).isoformat()
        session_id = f"mcp-{uuid.uuid4().hex[:12]}"

        row = McpPatchSessionF77(
            id=session_id,
            tenant_id=tenant_id,
            deck_id=req.deck_id,
            transport_mode=req.transport_mode,
            oauth_scope=req.oauth_scope,
            agent_client_id=req.agent_client_id,
            patch_ops_count=len(req.patch_ops),
            latency_ms=req.latency_ms,
            status=req.status,
            patch_digest_sha256=patch_digest,
            signature_hmac=signature,
            idempotency_key=idempotency_key,
            version=1,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        created_snapshots: list[McpSlideSnapshotF77] = []
        for s_idx in slide_indexes:
            snap_payload = f"{tenant_id}|{session_id}|{req.deck_id}|{s_idx}|{patch_digest}"
            snap = McpSlideSnapshotF77(
                id=f"snap-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                session_id=session_id,
                slide_index=s_idx,
                snapshot_sha256=compute_sha256_digest(snap_payload),
                is_undo_checkpoint=True,
                created_at=now_iso,
            )
            session.add(snap)
            created_snapshots.append(snap)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=session_id,
            data={
                "tenant_id": tenant_id,
                "deck_id": req.deck_id,
                "transport_mode": req.transport_mode,
                "patch_ops_count": row.patch_ops_count,
                "snapshots_created": len(created_snapshots),
            },
        )
        return cls._serialize(row, snapshots=created_snapshots, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(McpPatchSessionF77)
                    .where(McpPatchSessionF77.tenant_id == tenant_id)
                    .order_by(McpPatchSessionF77.created_at.desc())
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
                select(McpPatchSessionF77).where(
                    McpPatchSessionF77.tenant_id == tenant_id,
                    McpPatchSessionF77.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="MCP patch session not found")
        snaps = list(
            (
                await session.execute(
                    select(McpSlideSnapshotF77).where(
                        McpSlideSnapshotF77.tenant_id == tenant_id,
                        McpSlideSnapshotF77.session_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, snapshots=snaps)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateMcpPatchSessionRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(McpPatchSessionF77).where(
                    McpPatchSessionF77.tenant_id == tenant_id,
                    McpPatchSessionF77.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="MCP patch session not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock version conflict: expected {req.expected_version}, "
                    f"actual {row.version}"
                ),
            )
        next_transport = req.transport_mode if req.transport_mode is not None else row.transport_mode
        next_scope = req.oauth_scope if req.oauth_scope is not None else row.oauth_scope
        if req.transport_mode is not None or req.oauth_scope is not None:
            validate_transport_and_scope(next_transport, next_scope)
            row.transport_mode = next_transport
            row.oauth_scope = next_scope
        if req.status is not None:
            if req.status not in ALLOWED_STATUSES:
                raise HTTPException(status_code=400, detail=f"Invalid status '{req.status}'")
            row.status = req.status
        if req.latency_ms is not None:
            row.latency_ms = req.latency_ms

        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "transport_mode": row.transport_mode,
                "oauth_scope": row.oauth_scope,
                "agent_client_id": row.agent_client_id,
                "status": row.status,
                "latency_ms": row.latency_ms,
                "version": row.version + 1,
            },
            sort_keys=True,
        )
        row.patch_digest_sha256 = compute_sha256_digest(canonical)
        row.signature_hmac = compute_hmac_signature(
            row.tenant_id, row.idempotency_key, row.status, row.patch_digest_sha256
        )
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        await session.commit()
        await session.refresh(row)
        snaps = list(
            (
                await session.execute(
                    select(McpSlideSnapshotF77).where(
                        McpSlideSnapshotF77.tenant_id == tenant_id,
                        McpSlideSnapshotF77.session_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, snapshots=snaps)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(McpPatchSessionF77).where(
                    McpPatchSessionF77.tenant_id == tenant_id,
                    McpPatchSessionF77.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="MCP patch session not found")
        await session.execute(
            delete(McpSlideSnapshotF77).where(
                McpSlideSnapshotF77.tenant_id == tenant_id,
                McpSlideSnapshotF77.session_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
