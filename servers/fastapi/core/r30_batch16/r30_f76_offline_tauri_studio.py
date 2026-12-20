"""Core production service for R30-F76 (Offline Tauri Desktop Slide Studio)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from models.sql.r30_f76_offline_tauri_studio import (
    OfflineCrdtMergeF76,
    OfflineStudioSessionF76,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.offline_tauri_desktop_slide_studio.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f76"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f76-signing-secret"

VALID_SYNC_STATES: frozenset[str] = frozenset(
    {"offline_editing", "synced", "conflict_resolved"}
)
VALID_CONFLICT_STRATEGIES: frozenset[str] = frozenset(
    {"lww", "manual_keep_local", "manual_keep_remote"}
)


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F76_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Missing production signing secret for R30-F76",
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def compute_hmac_signature(
    tenant_id: str,
    idempotency_key: str,
    sync_state: str,
    offline_pptx_sha256: str,
    crdt_vector_clock_json: str,
) -> str:
    msg = (
        f"{tenant_id}|{idempotency_key}|{sync_state}|"
        f"{offline_pptx_sha256}|{crdt_vector_clock_json}"
    ).encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_signature(
    tenant_id: str,
    idempotency_key: str,
    sync_state: str,
    offline_pptx_sha256: str,
    crdt_vector_clock_json: str,
    expected: str,
) -> bool:
    computed = compute_hmac_signature(
        tenant_id,
        idempotency_key,
        sync_state,
        offline_pptx_sha256,
        crdt_vector_clock_json,
    )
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
                status_code=503,
                detail="R30-F76 circuit breaker open for tenant",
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
            raise HTTPException(status_code=429, detail="R30-F76 rate limit exceeded")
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
            status_code=400,
            detail="Cyclic offline studio sync dependency DAG detected",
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


async def generate_sse_events(tenant_id: str) -> AsyncIterator[str]:
    event = build_cloudevent(
        subject=tenant_id,
        data={"status": "ready", "feature": "R30-F76", "offline_studio": True},
    )
    yield f"event: offline_tauri_studio\ndata: {json.dumps(event)}\n\n"


class CrdtMergeInput(BaseModel):
    slide_index: int = Field(ge=0)
    conflict_strategy: str = "lww"
    merged_content: str = ""


class CreateOfflineStudioSessionRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    device_id: str = ""
    tauri_app_version: str = Field(default="1.0.0", min_length=1, max_length=32)
    local_ollama_model: str | None = Field(default=None, max_length=128)
    offline_pptx_bytes_b64: str | None = None
    offline_pptx_sha256: str | None = None
    crdt_vector_clock: dict[str, int] = Field(default_factory=dict)
    sync_state: str = "offline_editing"
    conflict_strategy: str = "lww"
    slide_index: int = Field(default=0, ge=0)
    crdt_merges: list[CrdtMergeInput] = Field(default_factory=list)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateOfflineStudioSessionRequest(BaseModel):
    expected_version: int = Field(ge=1)
    sync_state: str | None = None
    local_ollama_model: str | None = Field(default=None, max_length=128)
    crdt_vector_clock: dict[str, int] | None = None
    offline_pptx_sha256: str | None = None
    crdt_merges: list[CrdtMergeInput] = Field(default_factory=list)


def _validate_conflict_strategy(strategy: str) -> str:
    cleaned = strategy.strip()
    if cleaned not in VALID_CONFLICT_STRATEGIES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid conflict_strategy '{strategy}'. "
                f"Must be one of {sorted(VALID_CONFLICT_STRATEGIES)}"
            ),
        )
    return cleaned


def _validate_sync_state(sync_state: str) -> str:
    cleaned = sync_state.strip()
    if cleaned not in VALID_SYNC_STATES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid sync_state '{sync_state}'. "
                f"Must be one of {sorted(VALID_SYNC_STATES)}"
            ),
        )
    return cleaned


def _validate_device_id(device_id: str) -> str:
    cleaned = device_id.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="device_id must not be empty")
    if len(cleaned) > 128:
        raise HTTPException(status_code=400, detail="device_id exceeds 128 characters")
    return cleaned


def _resolve_pptx_sha256(
    *,
    deck_id: str,
    device_id: str,
    offline_pptx_bytes_b64: str | None,
    offline_pptx_sha256: str | None,
) -> str:
    if offline_pptx_bytes_b64 is not None:
        try:
            raw_bytes = base64.b64decode(offline_pptx_bytes_b64, validate=True)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid base64 encoding for offline_pptx_bytes_b64",
            ) from exc
        return compute_sha256_hex(raw_bytes)
    if offline_pptx_sha256:
        digest = offline_pptx_sha256.strip().lower()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise HTTPException(
                status_code=400,
                detail="offline_pptx_sha256 must be a 64-character hex SHA-256 digest",
            )
        return digest
    return compute_sha256_hex(f"{deck_id}|{device_id}".encode())


class OfflineTauriStudioService:
    """Async SQLModel service for R30-F76 Offline Tauri Desktop Slide Studio."""

    @staticmethod
    def _serialize(
        row: OfflineStudioSessionF76,
        merges: list[OfflineCrdtMergeF76] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            vector_clock = json.loads(row.crdt_vector_clock_json)
        except (ValueError, TypeError):
            vector_clock = {}
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "deck_id": row.deck_id,
            "device_id": row.device_id,
            "tauri_app_version": row.tauri_app_version,
            "local_ollama_model": row.local_ollama_model,
            "offline_pptx_sha256": row.offline_pptx_sha256,
            "crdt_vector_clock_json": row.crdt_vector_clock_json,
            "crdt_vector_clock": vector_clock,
            "sync_state": row.sync_state,
            "signature_hmac": row.signature_hmac,
            "signature_valid": verify_hmac_signature(
                row.tenant_id,
                row.idempotency_key,
                row.sync_state,
                row.offline_pptx_sha256,
                row.crdt_vector_clock_json,
                row.signature_hmac,
            ),
            "idempotency_key": row.idempotency_key,
            "version": row.version,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if merges is not None:
            payload["crdt_merges"] = [
                {
                    "id": m.id,
                    "session_id": m.session_id,
                    "slide_index": m.slide_index,
                    "conflict_strategy": m.conflict_strategy,
                    "merged_hash_sha256": m.merged_hash_sha256,
                    "created_at": m.created_at,
                }
                for m in merges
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
        idempotency_key: str,
        req: CreateOfflineStudioSessionRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        device_id = _validate_device_id(req.device_id)
        sync_state = _validate_sync_state(req.sync_state)
        default_strategy = _validate_conflict_strategy(req.conflict_strategy)
        merge_inputs = req.crdt_merges or [
            CrdtMergeInput(
                slide_index=req.slide_index,
                conflict_strategy=default_strategy,
                merged_content=f"{req.deck_id}:{req.slide_index}:{device_id}",
            )
        ]
        validated_merges = [
            (m.slide_index, _validate_conflict_strategy(m.conflict_strategy), m.merged_content)
            for m in merge_inputs
        ]

        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(OfflineStudioSessionF76).where(
                    OfflineStudioSessionF76.tenant_id == tenant_id,
                    OfflineStudioSessionF76.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            merges = list(
                (
                    await session.execute(
                        select(OfflineCrdtMergeF76).where(
                            OfflineCrdtMergeF76.tenant_id == tenant_id,
                            OfflineCrdtMergeF76.session_id == existing.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, merges=merges), False

        pptx_sha256 = _resolve_pptx_sha256(
            deck_id=req.deck_id,
            device_id=device_id,
            offline_pptx_bytes_b64=req.offline_pptx_bytes_b64,
            offline_pptx_sha256=req.offline_pptx_sha256,
        )
        vector_clock_json = json.dumps(req.crdt_vector_clock, sort_keys=True)
        signature = compute_hmac_signature(
            tenant_id,
            idempotency_key,
            sync_state,
            pptx_sha256,
            vector_clock_json,
        )
        now_iso = datetime.now(UTC).isoformat()
        session_id = f"ots-{uuid.uuid4().hex[:12]}"

        row = OfflineStudioSessionF76(
            id=session_id,
            tenant_id=tenant_id,
            deck_id=req.deck_id,
            device_id=device_id,
            tauri_app_version=req.tauri_app_version,
            local_ollama_model=req.local_ollama_model,
            offline_pptx_sha256=pptx_sha256,
            crdt_vector_clock_json=vector_clock_json,
            sync_state=sync_state,
            signature_hmac=signature,
            idempotency_key=idempotency_key,
            version=1,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        merge_rows: list[OfflineCrdtMergeF76] = []
        for slide_idx, strategy, content in validated_merges:
            merge_hash = compute_sha256_hex(
                f"{tenant_id}|{session_id}|{slide_idx}|{strategy}|{content}".encode()
            )
            merge_row = OfflineCrdtMergeF76(
                id=f"ocm-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                session_id=session_id,
                slide_index=slide_idx,
                conflict_strategy=strategy,
                merged_hash_sha256=merge_hash,
                created_at=now_iso,
            )
            session.add(merge_row)
            merge_rows.append(merge_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=session_id,
            data={
                "tenant_id": tenant_id,
                "deck_id": req.deck_id,
                "device_id": device_id,
                "sync_state": sync_state,
                "merge_count": len(merge_rows),
            },
        )
        return cls._serialize(row, merges=merge_rows, event=event), True

    @classmethod
    async def list_items(
        cls, session: AsyncSession, *, tenant_id: str
    ) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(OfflineStudioSessionF76)
                    .where(OfflineStudioSessionF76.tenant_id == tenant_id)
                    .order_by(OfflineStudioSessionF76.created_at.desc())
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
                select(OfflineStudioSessionF76).where(
                    OfflineStudioSessionF76.tenant_id == tenant_id,
                    OfflineStudioSessionF76.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(
                status_code=404, detail="Offline studio session not found"
            )
        merges = list(
            (
                await session.execute(
                    select(OfflineCrdtMergeF76).where(
                        OfflineCrdtMergeF76.tenant_id == tenant_id,
                        OfflineCrdtMergeF76.session_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, merges=merges)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateOfflineStudioSessionRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        if req.sync_state is not None:
            new_sync_state = _validate_sync_state(req.sync_state)
        else:
            new_sync_state = None

        validated_merges = [
            (m.slide_index, _validate_conflict_strategy(m.conflict_strategy), m.merged_content)
            for m in req.crdt_merges
        ]

        row = (
            await session.execute(
                select(OfflineStudioSessionF76).where(
                    OfflineStudioSessionF76.tenant_id == tenant_id,
                    OfflineStudioSessionF76.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(
                status_code=404, detail="Offline studio session not found"
            )
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock version conflict: expected "
                    f"{req.expected_version}, actual {row.version}"
                ),
            )

        if new_sync_state is not None:
            row.sync_state = new_sync_state
        if req.local_ollama_model is not None:
            row.local_ollama_model = req.local_ollama_model
        if req.crdt_vector_clock is not None:
            row.crdt_vector_clock_json = json.dumps(
                req.crdt_vector_clock, sort_keys=True
            )
        if req.offline_pptx_sha256 is not None:
            row.offline_pptx_sha256 = _resolve_pptx_sha256(
                deck_id=row.deck_id,
                device_id=row.device_id,
                offline_pptx_bytes_b64=None,
                offline_pptx_sha256=req.offline_pptx_sha256,
            )

        now_iso = datetime.now(UTC).isoformat()
        for slide_idx, strategy, content in validated_merges:
            merge_hash = compute_sha256_hex(
                f"{tenant_id}|{row.id}|{slide_idx}|{strategy}|{content}".encode()
            )
            session.add(
                OfflineCrdtMergeF76(
                    id=f"ocm-{uuid.uuid4().hex[:12]}",
                    tenant_id=tenant_id,
                    session_id=row.id,
                    slide_index=slide_idx,
                    conflict_strategy=strategy,
                    merged_hash_sha256=merge_hash,
                    created_at=now_iso,
                )
            )

        row.signature_hmac = compute_hmac_signature(
            row.tenant_id,
            row.idempotency_key,
            row.sync_state,
            row.offline_pptx_sha256,
            row.crdt_vector_clock_json,
        )
        row.version += 1
        row.updated_at = now_iso
        await session.commit()
        await session.refresh(row)

        merges = list(
            (
                await session.execute(
                    select(OfflineCrdtMergeF76).where(
                        OfflineCrdtMergeF76.tenant_id == tenant_id,
                        OfflineCrdtMergeF76.session_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, merges=merges)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(OfflineStudioSessionF76).where(
                    OfflineStudioSessionF76.tenant_id == tenant_id,
                    OfflineStudioSessionF76.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(
                status_code=404, detail="Offline studio session not found"
            )
        await session.execute(
            delete(OfflineCrdtMergeF76).where(
                OfflineCrdtMergeF76.tenant_id == tenant_id,
                OfflineCrdtMergeF76.session_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
