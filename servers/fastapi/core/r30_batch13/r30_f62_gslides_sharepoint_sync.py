"""Core production service for R30-F62 (Google Slides & M365 SharePoint Live Sync)."""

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
from models.sql.r30_f62_gslides_sharepoint_sync import (
    ExternalSyncLinkF62,
    ExternalSyncRevisionF62,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.google_slides_m365_sharepoint_live_sync.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f62"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f62-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F62_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Missing production signing secret for R30-F62",
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_sync_signature(
    tenant_id: str,
    idempotency_key: str,
    provider: str,
    external_file_id: str,
    status: str,
    token_fingerprint_sha256: str,
) -> str:
    msg = (
        f"{tenant_id}|{idempotency_key}|{provider}|"
        f"{external_file_id}|{status}|{token_fingerprint_sha256}"
    ).encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_sync_signature(
    tenant_id: str,
    idempotency_key: str,
    provider: str,
    external_file_id: str,
    status: str,
    token_fingerprint_sha256: str,
    expected: str,
) -> bool:
    computed = compute_sync_signature(
        tenant_id,
        idempotency_key,
        provider,
        external_file_id,
        status,
        token_fingerprint_sha256,
    )
    return hmac.compare_digest(computed, expected)


def validate_oauth_scopes(scopes: list[str]) -> str:
    """Validate scoped OAuth scopes; reject empty lists, blank entries, or wildcards."""
    cleaned = [s.strip() for s in scopes]
    if not cleaned:
        raise HTTPException(
            status_code=400,
            detail="OAuth scopes must not be empty",
        )
    for scope in cleaned:
        if not scope:
            raise HTTPException(
                status_code=400,
                detail="OAuth scopes must not contain blank entries",
            )
        if "*" in scope:
            raise HTTPException(
                status_code=400,
                detail=f"Wildcard OAuth scope is forbidden: {scope}",
            )
    deduped = sorted(set(cleaned))
    return ",".join(deduped)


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
                detail="R30-F62 circuit breaker open for tenant",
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
            raise HTTPException(status_code=429, detail="R30-F62 rate limit exceeded")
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
            detail="Cyclic slide sync dependency DAG detected",
        )


def compute_diff_summary(
    *,
    provider: str,
    direction: str,
    external_file_id: str,
    changed_slide_ids: list[str],
    conflict_strategy: str,
) -> tuple[int, str, str]:
    """Return deterministic (slides_changed_count, diff_summary_json, payload_sha256)."""
    normalized_slides = sorted({s.strip() for s in changed_slide_ids if s.strip()})
    slides_count = len(normalized_slides)
    summary_obj = {
        "provider": provider,
        "direction": direction,
        "external_file_id": external_file_id,
        "conflict_strategy": conflict_strategy,
        "changed_slide_ids": normalized_slides,
        "slides_changed_count": slides_count,
    }
    diff_summary_json = json.dumps(summary_obj, sort_keys=True, separators=(",", ":"))
    payload_sha256 = hashlib.sha256(diff_summary_json.encode()).hexdigest()
    return slides_count, diff_summary_json, payload_sha256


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


class CreateExternalSyncLinkRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    provider: Literal["google_slides", "m365_sharepoint"] = "google_slides"
    external_file_id: str = Field(min_length=1, max_length=256)
    sync_direction: Literal["push", "pull", "bidirectional"] = "bidirectional"
    oauth_scopes: list[str] = Field(default_factory=list)
    oauth_token_hint: str = Field(default="tok-default-scoped", min_length=4, max_length=512)
    conflict_strategy: Literal["last_write_wins", "manual_merge", "source_wins"] = (
        "last_write_wins"
    )
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)
    changed_slide_ids: list[str] = Field(default_factory=lambda: ["slide-1"])


class UpdateExternalSyncLinkRequest(BaseModel):
    expected_version: int = Field(ge=1)
    sync_direction: Literal["push", "pull", "bidirectional"] | None = None
    conflict_strategy: Literal["last_write_wins", "manual_merge", "source_wins"] | None = None
    status: Literal["active", "paused", "error", "archived"] | None = None
    oauth_scopes: list[str] | None = None
    changed_slide_ids: list[str] = Field(default_factory=list)


class GslidesSharepointSyncService:
    """Async SQLModel service for R30-F62 Google Slides & M365 SharePoint Live Sync."""

    @staticmethod
    def _serialize_revision(rev: ExternalSyncRevisionF62) -> dict[str, Any]:
        return {
            "id": rev.id,
            "sync_link_id": rev.sync_link_id,
            "tenant_id": rev.tenant_id,
            "direction": rev.direction,
            "slides_changed_count": rev.slides_changed_count,
            "diff_summary": json.loads(rev.diff_summary_json or "{}"),
            "payload_sha256": rev.payload_sha256,
            "synced_at": rev.synced_at,
        }

    @classmethod
    def _serialize(
        cls,
        row: ExternalSyncLinkF62,
        *,
        revisions: list[ExternalSyncRevisionF62] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "deck_id": row.deck_id,
            "provider": row.provider,
            "external_file_id": row.external_file_id,
            "sync_direction": row.sync_direction,
            "oauth_scopes": [s for s in row.oauth_scope_csv.split(",") if s],
            "oauth_scope_csv": row.oauth_scope_csv,
            "token_fingerprint_sha256": row.token_fingerprint_sha256,
            "conflict_strategy": row.conflict_strategy,
            "dependency_graph": json.loads(row.dependency_graph_json or "{}"),
            "sync_signature_hmac": row.sync_signature_hmac,
            "signature_valid": verify_sync_signature(
                row.tenant_id,
                row.idempotency_key,
                row.provider,
                row.external_file_id,
                row.status,
                row.token_fingerprint_sha256,
                row.sync_signature_hmac,
            ),
            "status": row.status,
            "version": row.version,
            "idempotency_key": row.idempotency_key,
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if revisions is not None:
            payload["revisions"] = [cls._serialize_revision(r) for r in revisions]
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
        req: CreateExternalSyncLinkRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        oauth_scope_csv = validate_oauth_scopes(req.oauth_scopes)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(ExternalSyncLinkF62).where(
                    ExternalSyncLinkF62.tenant_id == tenant_id,
                    ExternalSyncLinkF62.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            revs = (
                await session.execute(
                    select(ExternalSyncRevisionF62).where(
                        ExternalSyncRevisionF62.tenant_id == tenant_id,
                        ExternalSyncRevisionF62.sync_link_id == existing.id,
                    )
                )
            ).scalars().all()
            return cls._serialize(existing, revisions=list(revs)), False

        token_fp = hashlib.sha256(
            f"{tenant_id}|{req.provider}|{req.oauth_token_hint}".encode()
        ).hexdigest()
        dep_graph_json = json.dumps(
            {
                "nodes": sorted(set(req.dependency_nodes)),
                "edges": [list(e) for e in req.dependency_edges],
            },
            sort_keys=True,
        )
        link_status = "active"
        signature = compute_sync_signature(
            tenant_id,
            idempotency_key,
            req.provider,
            req.external_file_id,
            link_status,
            token_fp,
        )
        now_iso = datetime.now(UTC).isoformat()
        link_id = f"sync-{uuid.uuid4().hex[:12]}"

        row = ExternalSyncLinkF62(
            id=link_id,
            tenant_id=tenant_id,
            deck_id=req.deck_id,
            provider=req.provider,
            external_file_id=req.external_file_id,
            sync_direction=req.sync_direction,
            oauth_scope_csv=oauth_scope_csv,
            token_fingerprint_sha256=token_fp,
            conflict_strategy=req.conflict_strategy,
            dependency_graph_json=dep_graph_json,
            sync_signature_hmac=signature,
            status=link_status,
            version=1,
            idempotency_key=idempotency_key,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        slides_count, diff_json, payload_sha = compute_diff_summary(
            provider=req.provider,
            direction="pull" if req.sync_direction == "pull" else "push",
            external_file_id=req.external_file_id,
            changed_slide_ids=req.changed_slide_ids,
            conflict_strategy=req.conflict_strategy,
        )
        rev = ExternalSyncRevisionF62(
            id=f"rev-{uuid.uuid4().hex[:12]}",
            sync_link_id=link_id,
            tenant_id=tenant_id,
            direction="pull" if req.sync_direction == "pull" else "push",
            slides_changed_count=slides_count,
            diff_summary_json=diff_json,
            payload_sha256=payload_sha,
            synced_at=now_iso,
        )
        session.add(row)
        session.add(rev)
        await session.commit()
        await session.refresh(row)
        await session.refresh(rev)
        BREAKER.record_success(tenant_id)

        event = build_cloudevent(
            subject=link_id,
            data={
                "id": link_id,
                "provider": row.provider,
                "sync_direction": row.sync_direction,
                "slides_changed_count": slides_count,
                "payload_sha256": payload_sha,
            },
        )
        return cls._serialize(row, revisions=[rev], event=event), True

    @classmethod
    async def list_items(
        cls, session: AsyncSession, *, tenant_id: str
    ) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(ExternalSyncLinkF62).where(
                    ExternalSyncLinkF62.tenant_id == tenant_id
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
                select(ExternalSyncLinkF62).where(
                    ExternalSyncLinkF62.tenant_id == tenant_id,
                    ExternalSyncLinkF62.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="External sync link not found")
        revs = (
            await session.execute(
                select(ExternalSyncRevisionF62).where(
                    ExternalSyncRevisionF62.tenant_id == tenant_id,
                    ExternalSyncRevisionF62.sync_link_id == item_id,
                )
            )
        ).scalars().all()
        return cls._serialize(row, revisions=list(revs))

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateExternalSyncLinkRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ExternalSyncLinkF62).where(
                    ExternalSyncLinkF62.tenant_id == tenant_id,
                    ExternalSyncLinkF62.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="External sync link not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock conflict: expected version {req.expected_version}, "
                    f"got {row.version}"
                ),
            )
        if req.oauth_scopes is not None:
            row.oauth_scope_csv = validate_oauth_scopes(req.oauth_scopes)
        if req.sync_direction is not None:
            row.sync_direction = req.sync_direction
        if req.conflict_strategy is not None:
            row.conflict_strategy = req.conflict_strategy
        if req.status is not None:
            row.status = req.status
        row.version += 1
        now_iso = datetime.now(UTC).isoformat()
        row.updated_at = now_iso
        row.sync_signature_hmac = compute_sync_signature(
            tenant_id,
            row.idempotency_key,
            row.provider,
            row.external_file_id,
            row.status,
            row.token_fingerprint_sha256,
        )
        session.add(row)

        revs_to_return: list[ExternalSyncRevisionF62] = []
        if req.changed_slide_ids:
            slides_count, diff_json, payload_sha = compute_diff_summary(
                provider=row.provider,
                direction="pull" if row.sync_direction == "pull" else "push",
                external_file_id=row.external_file_id,
                changed_slide_ids=req.changed_slide_ids,
                conflict_strategy=row.conflict_strategy,
            )
            rev = ExternalSyncRevisionF62(
                id=f"rev-{uuid.uuid4().hex[:12]}",
                sync_link_id=row.id,
                tenant_id=tenant_id,
                direction="pull" if row.sync_direction == "pull" else "push",
                slides_changed_count=slides_count,
                diff_summary_json=diff_json,
                payload_sha256=payload_sha,
                synced_at=now_iso,
            )
            session.add(rev)
            revs_to_return.append(rev)

        await session.commit()
        await session.refresh(row)
        for rev in revs_to_return:
            await session.refresh(rev)

        all_revs = (
            await session.execute(
                select(ExternalSyncRevisionF62).where(
                    ExternalSyncRevisionF62.tenant_id == tenant_id,
                    ExternalSyncRevisionF62.sync_link_id == item_id,
                )
            )
        ).scalars().all()

        event = build_cloudevent(
            subject=row.id,
            data={"id": row.id, "version": row.version, "status": row.status},
        )
        return cls._serialize(row, revisions=list(all_revs), event=event)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ExternalSyncLinkF62).where(
                    ExternalSyncLinkF62.tenant_id == tenant_id,
                    ExternalSyncLinkF62.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="External sync link not found")
        await session.execute(
            delete(ExternalSyncRevisionF62).where(
                ExternalSyncRevisionF62.tenant_id == tenant_id,
                ExternalSyncRevisionF62.sync_link_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_revisions": True}
