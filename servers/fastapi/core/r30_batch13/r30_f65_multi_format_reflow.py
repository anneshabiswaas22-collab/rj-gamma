"""Core production service for R30-F65 (Multi-Format Reflow: 16:9 <-> Memo <-> Mobile)."""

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
from models.sql.r30_f65_multi_format_reflow import (
    ReflowDocumentF65,
    ReflowRenderTargetF65,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.multi_format_reflow.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f65"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f65-signing-secret"

FormatKind = Literal["16:9_deck", "a4_memo", "mobile_vertical_9_16"]
BlockKind = Literal["heading", "metric", "bullet", "callout", "quote", "chart"]

VIEWPORT_SPECS: dict[str, str] = {
    "16:9_deck": "1920x1080",
    "a4_memo": "210x297mm",
    "mobile_vertical_9_16": "1080x1920",
}


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F65_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F65")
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
            raise HTTPException(status_code=503, detail="R30-F65 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F65 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic reflow layout dependency DAG detected")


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


class SemanticAstBlock(BaseModel):
    block_id: str = Field(min_length=1, max_length=64)
    kind: BlockKind = "bullet"
    text: str = Field(min_length=1, max_length=2000)
    priority: int = Field(default=1, ge=1, le=5)


class CreateReflowDocumentRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    source_format: FormatKind = "16:9_deck"
    target_formats: list[FormatKind] = Field(
        default_factory=lambda: ["16:9_deck", "a4_memo", "mobile_vertical_9_16"]
    )
    semantic_ast: list[SemanticAstBlock] = Field(min_length=1, max_length=200)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateReflowDocumentRequest(BaseModel):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    semantic_ast: list[SemanticAstBlock] | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["compiled", "draft", "archived"] | None = None


def _compile_target_markup(title: str, fmt: str, blocks: list[SemanticAstBlock]) -> str:
    if fmt == "16:9_deck":
        sections = [
            f"<slide data-block='{b.block_id}' data-kind='{b.kind}'>{b.text}</slide>"
            for b in blocks
        ]
        return f"<deck aspect='16:9' title='{title}'>{''.join(sections)}</deck>"
    if fmt == "a4_memo":
        paras = [f"<section data-kind='{b.kind}'>{b.text}</section>" for b in blocks]
        return f"<memo page='A4' title='{title}'>{''.join(paras)}</memo>"
    cards = [
        f"<card data-priority='{b.priority}' data-kind='{b.kind}'>{b.text}</card>"
        for b in sorted(blocks, key=lambda item: item.priority)
    ]
    return f"<mobile-story aspect='9:16' title='{title}'>{''.join(cards)}</mobile-story>"


def _estimate_reading_time_sec(blocks: list[SemanticAstBlock]) -> int:
    total_words = sum(len(b.text.split()) for b in blocks)
    return max(15, round((total_words / 180.0) * 60.0))


class MultiFormatReflowService:
    """Async SQLModel service for R30-F65 Multi-Format Reflow (16:9 <-> Memo <-> Mobile)."""

    @staticmethod
    def _serialize(
        row: ReflowDocumentF65,
        targets: list[ReflowRenderTargetF65] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "title": row.title,
            "source_format": row.source_format,
            "semantic_ast": json.loads(row.semantic_ast_json),
            "target_formats": [f for f in row.target_formats_csv.split(",") if f],
            "block_count": row.block_count,
            "reading_time_sec": row.reading_time_sec,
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
        if targets is not None:
            payload["render_targets"] = [
                {
                    "id": t.id,
                    "target_format": t.target_format,
                    "viewport_spec": t.viewport_spec,
                    "output_sha256": t.output_sha256,
                    "byte_size": t.byte_size,
                    "created_at": t.created_at,
                }
                for t in targets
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
        req: CreateReflowDocumentRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if not req.target_formats:
            raise HTTPException(status_code=400, detail="At least one reflow target format is required")
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(ReflowDocumentF65).where(
                    ReflowDocumentF65.tenant_id == tenant_id,
                    ReflowDocumentF65.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            targets = list(
                (
                    await session.execute(
                        select(ReflowRenderTargetF65).where(
                            ReflowRenderTargetF65.tenant_id == tenant_id,
                            ReflowRenderTargetF65.reflow_document_id == existing.id,
                        )
                    )
                ).scalars().all()
            )
            return cls._serialize(existing, targets=targets), False

        unique_targets = list(dict.fromkeys(req.target_formats))
        ast_dicts = [b.model_dump() for b in req.semantic_ast]
        ast_json = json.dumps(ast_dicts, sort_keys=True)
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "title": req.title,
                "source_format": req.source_format,
                "target_formats": unique_targets,
                "semantic_ast": ast_dicts,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "compiled"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        doc_id = f"rfl-{uuid.uuid4().hex[:12]}"

        row = ReflowDocumentF65(
            id=doc_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            title=req.title,
            source_format=req.source_format,
            semantic_ast_json=ast_json,
            target_formats_csv=",".join(unique_targets),
            block_count=len(req.semantic_ast),
            reading_time_sec=_estimate_reading_time_sec(req.semantic_ast),
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        target_rows: list[ReflowRenderTargetF65] = []
        for fmt in unique_targets:
            markup = _compile_target_markup(req.title, fmt, req.semantic_ast)
            t_row = ReflowRenderTargetF65(
                id=f"tgt-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                reflow_document_id=doc_id,
                target_format=fmt,
                viewport_spec=VIEWPORT_SPECS[fmt],
                rendered_markup=markup,
                output_sha256=hashlib.sha256(markup.encode()).hexdigest(),
                byte_size=len(markup.encode()),
                created_at=now_iso,
            )
            session.add(t_row)
            target_rows.append(t_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=doc_id,
            data={"tenant_id": tenant_id, "formats": unique_targets, "block_count": row.block_count},
        )
        return cls._serialize(row, targets=target_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(ReflowDocumentF65)
                    .where(ReflowDocumentF65.tenant_id == tenant_id)
                    .order_by(ReflowDocumentF65.created_at.desc())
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
                select(ReflowDocumentF65).where(
                    ReflowDocumentF65.tenant_id == tenant_id,
                    ReflowDocumentF65.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Reflow document not found")
        targets = list(
            (
                await session.execute(
                    select(ReflowRenderTargetF65).where(
                        ReflowRenderTargetF65.tenant_id == tenant_id,
                        ReflowRenderTargetF65.reflow_document_id == row.id,
                    )
                )
            ).scalars().all()
        )
        return cls._serialize(row, targets=targets)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateReflowDocumentRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ReflowDocumentF65).where(
                    ReflowDocumentF65.tenant_id == tenant_id,
                    ReflowDocumentF65.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Reflow document not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )

        if req.title is not None:
            row.title = req.title
        if req.semantic_ast is not None:
            ast_dicts = [b.model_dump() for b in req.semantic_ast]
            row.semantic_ast_json = json.dumps(ast_dicts, sort_keys=True)
            row.block_count = len(req.semantic_ast)
            row.reading_time_sec = _estimate_reading_time_sec(req.semantic_ast)
        if req.status is not None:
            row.status = req.status

        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "title": row.title,
                "source_format": row.source_format,
                "target_formats": row.target_formats_csv.split(","),
                "semantic_ast": json.loads(row.semantic_ast_json),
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
                select(ReflowDocumentF65).where(
                    ReflowDocumentF65.tenant_id == tenant_id,
                    ReflowDocumentF65.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Reflow document not found")
        await session.execute(
            delete(ReflowRenderTargetF65).where(
                ReflowRenderTargetF65.tenant_id == tenant_id,
                ReflowRenderTargetF65.reflow_document_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
