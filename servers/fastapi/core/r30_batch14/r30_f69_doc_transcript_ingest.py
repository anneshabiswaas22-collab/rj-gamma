"""Core production service for R30-F69 (PDF/DOCX/Meeting-Transcript-to-Deck Ingest)."""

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
from models.sql.r30_f69_doc_transcript_ingest import (
    DistilledSlideNodeF69,
    IngestPipelineF69,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.pdf_docx_meeting_transcript_to_deck_ingest.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f69"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f69-signing-secret"

SourceType = Literal["pdf", "docx", "meeting_transcript"]
PipelineStatus = Literal["ingested", "draft", "archived"]

_WHITESPACE_RE = re.compile(r"\s+")


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F69_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Missing production signing secret for R30-F69",
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_hmac_checksum(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload_hash: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload_hash: str,
    expected: str,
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
                status_code=503,
                detail="R30-F69 circuit breaker open for tenant",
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
            raise HTTPException(status_code=429, detail="R30-F69 rate limit exceeded")
        self._state[tenant_id] = (tokens - cost, now)


BREAKER = SlidingWindowCircuitBreaker()
LIMITER = AdaptiveTokenBucketLimiter()


def validate_dag_acyclic(nodes: list[str], edges: list[tuple[str, str]]) -> None:
    """Kahn's topological sort cycle validation (raises HTTP 400 on cycles)."""
    in_degree: dict[str, int] = dict.fromkeys(nodes, 0)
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
            detail="Cyclic ingest pipeline dependency DAG detected",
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


class RawTextChunk(BaseModel):
    label: str = Field(default="", max_length=120)
    citation_ref: str = Field(default="", max_length=160)
    text: str = Field(default="", max_length=20000)


class CreateIngestPipelineRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    source_type: SourceType = "pdf"
    source_filename: str = Field(min_length=1, max_length=255)
    ephemeral_retention: bool = True
    raw_chunks: list[RawTextChunk] = Field(default_factory=list, max_length=200)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateIngestPipelineRequest(BaseModel):
    expected_version: int = Field(ge=1)
    source_filename: str | None = Field(default=None, min_length=1, max_length=255)
    ephemeral_retention: bool | None = None
    raw_chunks: list[RawTextChunk] | None = Field(default=None, max_length=200)
    status: PipelineStatus | None = None


def _normalize_text(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def _distill_chunks(
    source_type: SourceType,
    chunks: list[RawTextChunk],
) -> tuple[str, list[dict[str, Any]]]:
    """Deterministically distill raw text chunks into ordered slide specs with citation anchors."""
    if not chunks:
        raise HTTPException(
            status_code=400,
            detail="Ingest content cannot be empty: provide at least one text chunk",
        )

    distilled: list[dict[str, Any]] = []
    source_material: list[str] = []
    slide_order = 1

    for idx, chunk in enumerate(chunks, start=1):
        lines = [line.strip() for line in chunk.text.splitlines() if line.strip()]
        normalized = _normalize_text(chunk.text)
        if not normalized:
            continue

        source_material.append(f"{idx}:{chunk.citation_ref}:{normalized}")
        heading_candidate = chunk.label.strip() or (lines[0] if lines else normalized)
        heading = _normalize_text(heading_candidate)[:200]

        if len(lines) > 1:
            body_text = _normalize_text(" ".join(lines[1:]))
        else:
            body_text = normalized
        summary_text = body_text[:600]

        citation_ref = chunk.citation_ref.strip() or f"{source_type}:chunk-{idx}"
        distilled.append(
            {
                "slide_order": slide_order,
                "heading": heading,
                "summary_text": summary_text,
                "source_citation_ref": citation_ref[:160],
            }
        )
        slide_order += 1

    if not distilled:
        raise HTTPException(
            status_code=400,
            detail="Ingest content cannot be empty or whitespace-only",
        )

    source_sha256 = hashlib.sha256("\n".join(source_material).encode()).hexdigest()
    return source_sha256, distilled


class DocTranscriptIngestService:
    """Async SQLModel service for R30-F69 PDF/DOCX/Meeting-Transcript-to-Deck Ingest."""

    @staticmethod
    def _serialize(
        row: IngestPipelineF69,
        slide_nodes: list[DistilledSlideNodeF69] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "source_type": row.source_type,
            "source_filename": row.source_filename,
            "source_sha256": row.source_sha256,
            "ephemeral_retention": row.ephemeral_retention,
            "slide_count": row.slide_count,
            "citation_anchor_count": row.citation_anchor_count,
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
        if slide_nodes is not None:
            payload["slide_nodes"] = [
                {
                    "id": node.id,
                    "slide_order": node.slide_order,
                    "heading": node.heading,
                    "summary_text": node.summary_text,
                    "source_citation_ref": node.source_citation_ref,
                    "created_at": node.created_at,
                }
                for node in slide_nodes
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
        req: CreateIngestPipelineRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(IngestPipelineF69).where(
                    IngestPipelineF69.tenant_id == tenant_id,
                    IngestPipelineF69.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            nodes = list(
                (
                    await session.execute(
                        select(DistilledSlideNodeF69)
                        .where(
                            DistilledSlideNodeF69.tenant_id == tenant_id,
                            DistilledSlideNodeF69.pipeline_id == existing.id,
                        )
                        .order_by(DistilledSlideNodeF69.slide_order.asc())
                    )
                ).scalars().all()
            )
            return cls._serialize(existing, slide_nodes=nodes), False

        source_sha256, distilled_specs = _distill_chunks(req.source_type, req.raw_chunks)
        citation_count = len({item["source_citation_ref"] for item in distilled_specs})
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "source_type": req.source_type,
                "source_filename": req.source_filename,
                "source_sha256": source_sha256,
                "ephemeral_retention": req.ephemeral_retention,
                "slide_count": len(distilled_specs),
                "citation_anchor_count": citation_count,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "ingested"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        pipeline_id = f"ing-{uuid.uuid4().hex[:12]}"

        row = IngestPipelineF69(
            id=pipeline_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            source_type=req.source_type,
            source_filename=req.source_filename,
            source_sha256=source_sha256,
            ephemeral_retention=req.ephemeral_retention,
            slide_count=len(distilled_specs),
            citation_anchor_count=citation_count,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        node_rows: list[DistilledSlideNodeF69] = []
        for spec in distilled_specs:
            n_row = DistilledSlideNodeF69(
                id=f"dsn-{uuid.uuid4().hex[:12]}",
                pipeline_id=pipeline_id,
                tenant_id=tenant_id,
                slide_order=spec["slide_order"],
                heading=spec["heading"],
                summary_text=spec["summary_text"],
                source_citation_ref=spec["source_citation_ref"],
                created_at=now_iso,
            )
            session.add(n_row)
            node_rows.append(n_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=pipeline_id,
            data={
                "tenant_id": tenant_id,
                "source_type": row.source_type,
                "slide_count": row.slide_count,
                "citation_anchor_count": row.citation_anchor_count,
                "ephemeral_retention": row.ephemeral_retention,
            },
        )
        return cls._serialize(row, slide_nodes=node_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(IngestPipelineF69)
                    .where(IngestPipelineF69.tenant_id == tenant_id)
                    .order_by(IngestPipelineF69.created_at.desc())
                )
            ).scalars().all()
        )
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(IngestPipelineF69).where(
                    IngestPipelineF69.tenant_id == tenant_id,
                    IngestPipelineF69.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Ingest pipeline not found")
        nodes = list(
            (
                await session.execute(
                    select(DistilledSlideNodeF69)
                    .where(
                        DistilledSlideNodeF69.tenant_id == tenant_id,
                        DistilledSlideNodeF69.pipeline_id == row.id,
                    )
                    .order_by(DistilledSlideNodeF69.slide_order.asc())
                )
            ).scalars().all()
        )
        return cls._serialize(row, slide_nodes=nodes)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateIngestPipelineRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(IngestPipelineF69).where(
                    IngestPipelineF69.tenant_id == tenant_id,
                    IngestPipelineF69.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Ingest pipeline not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock version conflict: expected {req.expected_version}, "
                    f"actual {row.version}"
                ),
            )

        if req.source_filename is not None:
            row.source_filename = req.source_filename
        if req.ephemeral_retention is not None:
            row.ephemeral_retention = req.ephemeral_retention
        if req.status is not None:
            row.status = req.status

        now_iso = datetime.now(UTC).isoformat()
        updated_nodes: list[DistilledSlideNodeF69] | None = None
        if req.raw_chunks is not None:
            source_sha256, distilled_specs = _distill_chunks(
                row.source_type,  # type: ignore[arg-type]
                req.raw_chunks,
            )
            await session.execute(
                delete(DistilledSlideNodeF69).where(
                    DistilledSlideNodeF69.tenant_id == tenant_id,
                    DistilledSlideNodeF69.pipeline_id == row.id,
                )
            )
            updated_nodes = []
            for spec in distilled_specs:
                n_row = DistilledSlideNodeF69(
                    id=f"dsn-{uuid.uuid4().hex[:12]}",
                    pipeline_id=row.id,
                    tenant_id=tenant_id,
                    slide_order=spec["slide_order"],
                    heading=spec["heading"],
                    summary_text=spec["summary_text"],
                    source_citation_ref=spec["source_citation_ref"],
                    created_at=now_iso,
                )
                session.add(n_row)
                updated_nodes.append(n_row)
            row.source_sha256 = source_sha256
            row.slide_count = len(distilled_specs)
            row.citation_anchor_count = len({item["source_citation_ref"] for item in distilled_specs})

        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "source_type": row.source_type,
                "source_filename": row.source_filename,
                "source_sha256": row.source_sha256,
                "ephemeral_retention": row.ephemeral_retention,
                "slide_count": row.slide_count,
                "citation_anchor_count": row.citation_anchor_count,
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.audit_checksum = compute_hmac_checksum(
            row.tenant_id,
            row.idempotency_key,
            row.status,
            row.payload_hash,
        )
        row.version += 1
        row.updated_at = now_iso
        await session.commit()
        await session.refresh(row)
        return cls._serialize(row, slide_nodes=updated_nodes)

    @classmethod
    async def delete_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(IngestPipelineF69).where(
                    IngestPipelineF69.tenant_id == tenant_id,
                    IngestPipelineF69.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Ingest pipeline not found")
        await session.execute(
            delete(DistilledSlideNodeF69).where(
                DistilledSlideNodeF69.tenant_id == tenant_id,
                DistilledSlideNodeF69.pipeline_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
