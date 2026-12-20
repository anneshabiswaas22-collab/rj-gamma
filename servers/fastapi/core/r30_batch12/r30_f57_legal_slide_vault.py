"""Core production service for R30-F57 (Synced Corporate Slide & Legal-Footer Vault)."""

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
from models.sql.r30_f57_legal_slide_vault import (
    SyncedVaultSlideF57,
    VaultPushPropagationF57,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.synced_corporate_slide_legal_footer_vault.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f57"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f57-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F57_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F57")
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
            raise HTTPException(status_code=503, detail="R30-F57 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F57 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic vault slide propagation DAG detected")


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


def _compute_content_sha256(vault_key: str, title: str, legal_footer_text: str) -> str:
    return hashlib.sha256(f"{vault_key}|{title}|{legal_footer_text}".encode()).hexdigest()


class CreateLegalSlideRequest(BaseModel):
    vault_key: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=160)
    legal_footer_text: str = Field(min_length=1, max_length=1024)
    legal_locked: bool = True
    target_deck_ids: list[str] = Field(default_factory=list)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateLegalSlideRequest(BaseModel):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    legal_footer_text: str | None = Field(default=None, min_length=1, max_length=1024)
    legal_override: bool = False
    status: Literal["active", "draft", "archived"] | None = None


class LegalSlideVaultService:
    """Async SQLModel service for R30-F57 Synced Corporate Slide & Legal-Footer Vault."""

    @staticmethod
    def _serialize(row: SyncedVaultSlideF57, event: dict[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "vault_key": row.vault_key,
            "title": row.title,
            "legal_footer_text": row.legal_footer_text,
            "legal_locked": row.legal_locked,
            "linked_decks_count": row.linked_decks_count,
            "content_sha256": row.content_sha256,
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
        req: CreateLegalSlideRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(SyncedVaultSlideF57).where(
                    SyncedVaultSlideF57.tenant_id == tenant_id,
                    SyncedVaultSlideF57.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            return cls._serialize(existing), False

        unique_deck_ids = list(dict.fromkeys(req.target_deck_ids))
        linked_count = len(unique_deck_ids)
        status = "active"
        content_sha256 = _compute_content_sha256(req.vault_key, req.title, req.legal_footer_text)
        canonical = json.dumps(
            {
                "vault_key": req.vault_key,
                "title": req.title,
                "legal_footer_text": req.legal_footer_text,
                "legal_locked": req.legal_locked,
                "target_deck_ids": unique_deck_ids,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        vid = f"vlt-{uuid.uuid4().hex[:12]}"

        row = SyncedVaultSlideF57(
            id=vid,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            vault_key=req.vault_key,
            title=req.title,
            legal_footer_text=req.legal_footer_text,
            legal_locked=req.legal_locked,
            linked_decks_count=linked_count,
            content_sha256=content_sha256,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        for deck_id in unique_deck_ids:
            session.add(
                VaultPushPropagationF57(
                    id=f"prp-{uuid.uuid4().hex[:12]}",
                    tenant_id=tenant_id,
                    vault_slide_id=vid,
                    target_deck_id=deck_id,
                    synced_version=1,
                    propagation_status="synced",
                    created_at=now_iso,
                )
            )
        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=vid,
            data={
                "id": vid,
                "vault_key": row.vault_key,
                "legal_locked": row.legal_locked,
                "linked_decks_count": linked_count,
                "content_sha256": content_sha256,
            },
        )
        return cls._serialize(row, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(SyncedVaultSlideF57).where(SyncedVaultSlideF57.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SyncedVaultSlideF57).where(
                    SyncedVaultSlideF57.tenant_id == tenant_id,
                    SyncedVaultSlideF57.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Vault slide not found")
        return cls._serialize(row)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateLegalSlideRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SyncedVaultSlideF57).where(
                    SyncedVaultSlideF57.tenant_id == tenant_id,
                    SyncedVaultSlideF57.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Vault slide not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock conflict: expected version {req.expected_version}, got {row.version}",
            )
        if (
            row.legal_locked
            and req.legal_footer_text is not None
            and req.legal_footer_text != row.legal_footer_text
            and not req.legal_override
        ):
            raise HTTPException(
                status_code=403,
                detail="Legal footer is locked; set legal_override=true to modify",
            )
        if req.title is not None:
            row.title = req.title
        if req.legal_footer_text is not None:
            row.legal_footer_text = req.legal_footer_text
        if req.status is not None:
            row.status = req.status
        row.content_sha256 = _compute_content_sha256(row.vault_key, row.title, row.legal_footer_text)
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        row.audit_checksum = compute_hmac_checksum(
            tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        session.add(row)
        await session.execute(
            update(VaultPushPropagationF57)
            .where(
                VaultPushPropagationF57.tenant_id == tenant_id,
                VaultPushPropagationF57.vault_slide_id == item_id,
            )
            .values(synced_version=row.version, propagation_status="synced")
        )
        await session.commit()
        await session.refresh(row)
        event = build_cloudevent(
            subject=row.id,
            data={
                "id": row.id,
                "version": row.version,
                "status": row.status,
                "content_sha256": row.content_sha256,
            },
        )
        return cls._serialize(row, event=event)

    @classmethod
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SyncedVaultSlideF57).where(
                    SyncedVaultSlideF57.tenant_id == tenant_id,
                    SyncedVaultSlideF57.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Vault slide not found")
        await session.execute(
            delete(VaultPushPropagationF57).where(
                VaultPushPropagationF57.tenant_id == tenant_id,
                VaultPushPropagationF57.vault_slide_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_propagations": True}
