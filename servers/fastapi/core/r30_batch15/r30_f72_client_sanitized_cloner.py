"""Core production service for R30-F72 (Client-Sanitized Case-Study Deck Cloner)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from models.sql.r30_f72_client_sanitized_cloner import (
    RedactionEntityF72,
    SanitizedCloneF72,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.client_sanitized_case_study_deck_cloner.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f72"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f72-signing-secret"

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
CURRENCY_METRIC_RE = re.compile(
    r"(?:[$€£¥]|USD\s*|EUR\s*|GBP\s*)\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[KMBkmb]|%|x)?"
)


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F72_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F72"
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
                status_code=503, detail="R30-F72 circuit breaker open for tenant"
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
            raise HTTPException(status_code=429, detail="R30-F72 rate limit exceeded")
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
            status_code=400, detail="Cyclic sanitization pipeline dependency DAG detected"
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


def _validate_replacement_alias(source_client_name: str, replacement_alias: str) -> None:
    if source_client_name.strip().lower() in replacement_alias.strip().lower():
        raise HTTPException(
            status_code=400,
            detail="Replacement alias must not contain the source client name",
        )


def _sanitize_content(
    source_text: str,
    source_client_name: str,
    replacement_alias: str,
    logo_refs: list[str],
) -> tuple[str, list[tuple[str, str, int]], int, bool]:
    """Deterministically redact client name, emails, currency metrics, and logo refs."""
    _validate_replacement_alias(source_client_name, replacement_alias)
    entities: list[tuple[str, str, int]] = []
    text = source_text
    total_redactions = 0

    client_pattern = re.compile(re.escape(source_client_name.strip()), re.IGNORECASE)
    text, client_hits = client_pattern.subn(replacement_alias, text)
    if client_hits:
        entities.append(("client_name", replacement_alias, client_hits))
        total_redactions += client_hits

    text, email_hits = EMAIL_RE.subn("[REDACTED_EMAIL]", text)
    if email_hits:
        entities.append(("email", "[REDACTED_EMAIL]", email_hits))
        total_redactions += email_hits

    text, metric_hits = CURRENCY_METRIC_RE.subn("[REDACTED_METRIC]", text)
    if metric_hits:
        entities.append(("currency_metric", "[REDACTED_METRIC]", metric_hits))
        total_redactions += metric_hits

    logo_hits_total = 0
    for ref in logo_refs:
        cleaned = ref.strip()
        if not cleaned:
            continue
        ref_pattern = re.compile(re.escape(cleaned), re.IGNORECASE)
        text, ref_hits = ref_pattern.subn("[REDACTED_LOGO]", text)
        logo_hits_total += ref_hits
    if logo_hits_total:
        entities.append(("logo_ref", "[REDACTED_LOGO]", logo_hits_total))
        total_redactions += logo_hits_total

    zero_leak_verified = source_client_name.strip().lower() not in text.lower()
    if not zero_leak_verified:
        raise HTTPException(
            status_code=400,
            detail="Sanitization failed zero-leak verification for source client name",
        )
    return text, entities, total_redactions, zero_leak_verified


class CreateSanitizedCloneRequest(BaseModel):
    source_deck_id: str = Field(min_length=1, max_length=128)
    source_client_name: str = Field(min_length=1, max_length=160)
    replacement_alias: str = Field(min_length=1, max_length=160)
    source_text: str = Field(min_length=1, max_length=50000)
    logo_refs: list[str] = Field(default_factory=list, max_length=32)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateSanitizedCloneRequest(BaseModel):
    expected_version: int = Field(ge=1)
    replacement_alias: str | None = Field(default=None, min_length=1, max_length=160)
    status: Literal["sanitized", "approved", "archived"] | None = None


class ClientSanitizedClonerService:
    """Async SQLModel service for R30-F72 Client-Sanitized Case-Study Deck Cloner."""

    @staticmethod
    def _serialize(
        row: SanitizedCloneF72,
        entities: list[RedactionEntityF72] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "source_deck_id": row.source_deck_id,
            "source_client_name": row.source_client_name,
            "replacement_alias": row.replacement_alias,
            "sanitized_text": row.sanitized_text,
            "entity_redaction_count": row.entity_redaction_count,
            "zero_leak_verified": row.zero_leak_verified,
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
        if entities is not None:
            payload["entities"] = [
                {
                    "id": e.id,
                    "clone_id": e.clone_id,
                    "entity_type": e.entity_type,
                    "replacement_token": e.replacement_token,
                    "occurrence_count": e.occurrence_count,
                    "created_at": e.created_at,
                }
                for e in entities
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
        req: CreateSanitizedCloneRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        _validate_replacement_alias(req.source_client_name, req.replacement_alias)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(SanitizedCloneF72).where(
                    SanitizedCloneF72.tenant_id == tenant_id,
                    SanitizedCloneF72.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            entities = list(
                (
                    await session.execute(
                        select(RedactionEntityF72).where(
                            RedactionEntityF72.tenant_id == tenant_id,
                            RedactionEntityF72.clone_id == existing.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, entities=entities), False

        sanitized_text, flat_entities, total_redactions, zero_leak = _sanitize_content(
            req.source_text,
            req.source_client_name,
            req.replacement_alias,
            req.logo_refs,
        )
        canonical = json.dumps(
            {
                "source_deck_id": req.source_deck_id,
                "source_client_name": req.source_client_name,
                "replacement_alias": req.replacement_alias,
                "sanitized_text": sanitized_text,
                "entity_redaction_count": total_redactions,
                "zero_leak_verified": zero_leak,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "sanitized"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        clone_id = f"scn-{uuid.uuid4().hex[:12]}"

        row = SanitizedCloneF72(
            id=clone_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            source_deck_id=req.source_deck_id,
            source_client_name=req.source_client_name,
            replacement_alias=req.replacement_alias,
            sanitized_text=sanitized_text,
            entity_redaction_count=total_redactions,
            zero_leak_verified=zero_leak,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        entity_rows: list[RedactionEntityF72] = []
        for entity_type, token, count in flat_entities:
            e_row = RedactionEntityF72(
                id=f"red-{uuid.uuid4().hex[:12]}",
                clone_id=clone_id,
                tenant_id=tenant_id,
                entity_type=entity_type,
                replacement_token=token,
                occurrence_count=count,
                created_at=now_iso,
            )
            session.add(e_row)
            entity_rows.append(e_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=clone_id,
            data={
                "tenant_id": tenant_id,
                "source_deck_id": req.source_deck_id,
                "entity_redaction_count": total_redactions,
                "zero_leak_verified": zero_leak,
            },
        )
        return cls._serialize(row, entities=entity_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(SanitizedCloneF72)
                    .where(SanitizedCloneF72.tenant_id == tenant_id)
                    .order_by(SanitizedCloneF72.created_at.desc())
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
                select(SanitizedCloneF72).where(
                    SanitizedCloneF72.tenant_id == tenant_id,
                    SanitizedCloneF72.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Sanitized clone not found")
        entities = list(
            (
                await session.execute(
                    select(RedactionEntityF72).where(
                        RedactionEntityF72.tenant_id == tenant_id,
                        RedactionEntityF72.clone_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, entities=entities)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateSanitizedCloneRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SanitizedCloneF72).where(
                    SanitizedCloneF72.tenant_id == tenant_id,
                    SanitizedCloneF72.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Sanitized clone not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock version conflict: expected {req.expected_version}, "
                    f"actual {row.version}"
                ),
            )
        if req.replacement_alias is not None:
            _validate_replacement_alias(row.source_client_name, req.replacement_alias)
            old_alias = row.replacement_alias
            row.sanitized_text = row.sanitized_text.replace(old_alias, req.replacement_alias)
            row.replacement_alias = req.replacement_alias
            row.zero_leak_verified = (
                row.source_client_name.strip().lower() not in row.sanitized_text.lower()
            )
        if req.status is not None:
            row.status = req.status

        canonical = json.dumps(
            {
                "source_deck_id": row.source_deck_id,
                "source_client_name": row.source_client_name,
                "replacement_alias": row.replacement_alias,
                "sanitized_text": row.sanitized_text,
                "entity_redaction_count": row.entity_redaction_count,
                "zero_leak_verified": row.zero_leak_verified,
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
                select(SanitizedCloneF72).where(
                    SanitizedCloneF72.tenant_id == tenant_id,
                    SanitizedCloneF72.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Sanitized clone not found")
        await session.execute(
            delete(RedactionEntityF72).where(
                RedactionEntityF72.tenant_id == tenant_id,
                RedactionEntityF72.clone_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
