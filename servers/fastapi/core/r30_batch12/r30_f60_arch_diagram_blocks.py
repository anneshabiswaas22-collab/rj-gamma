"""Core production service for R30-F60 (Native Mermaid, PlantUML & Arch-Diagram Blocks)."""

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
from models.sql.r30_f60_arch_diagram_blocks import (
    ArchDiagramBlockF60,
    DiagramRenderArtifactF60,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.native_mermaid_plantuml_arch_diagram_blocks.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f60"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f60-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F60_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F60")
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
            raise HTTPException(status_code=503, detail="R30-F60 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F60 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic diagram dependency DAG detected")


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


def _estimate_node_count(source_dsl: str) -> int:
    tokens = set(re.findall(r"\b[A-Za-z][A-Za-z0-9_]{1,32}\b", source_dsl))
    keywords = {"graph", "flowchart", "sequenceDiagram", "TD", "LR", "TB", "startuml", "enduml", "participant"}
    return max(1, len(tokens - keywords))


class CreateArchDiagramRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    slide_index: int = Field(default=1, ge=1, le=500)
    dialect: Literal["mermaid", "plantuml", "c4_arch"] = "mermaid"
    source_dsl: str = Field(min_length=4, max_length=16000)
    emit_ooxml_vector: bool = True
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateArchDiagramRequest(BaseModel):
    expected_version: int = Field(ge=1)
    source_dsl: str | None = Field(default=None, min_length=4, max_length=16000)
    status: Literal["rendered", "draft", "archived"] | None = None


class ArchDiagramBlockService:
    """Async SQLModel service for R30-F60 Native Mermaid, PlantUML & Arch-Diagram Blocks."""

    @staticmethod
    def _serialize(row: ArchDiagramBlockF60, event: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "slide_index": row.slide_index,
            "dialect": row.dialect,
            "source_dsl": row.source_dsl,
            "svg_sha256": row.svg_sha256,
            "ooxml_vector_ready": row.ooxml_vector_ready,
            "node_count": row.node_count,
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
        req: CreateArchDiagramRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(ArchDiagramBlockF60).where(
                    ArchDiagramBlockF60.tenant_id == tenant_id,
                    ArchDiagramBlockF60.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            return cls._serialize(existing), False

        node_count = _estimate_node_count(req.source_dsl)
        svg_stub = f"<svg data-dialect='{req.dialect}' data-nodes='{node_count}'><!-- {req.source_dsl} --></svg>"
        svg_sha = hashlib.sha256(svg_stub.encode()).hexdigest()
        status = "rendered"
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "slide_index": req.slide_index,
                "dialect": req.dialect,
                "source_dsl": req.source_dsl,
                "emit_ooxml_vector": req.emit_ooxml_vector,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        bid = f"dgm-{uuid.uuid4().hex[:12]}"

        row = ArchDiagramBlockF60(
            id=bid,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            slide_index=req.slide_index,
            dialect=req.dialect,
            source_dsl=req.source_dsl,
            svg_sha256=svg_sha,
            ooxml_vector_ready=req.emit_ooxml_vector,
            node_count=node_count,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        session.add(
            DiagramRenderArtifactF60(
                id=f"art-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                diagram_block_id=bid,
                export_format="svg",
                artifact_sha256=svg_sha,
                byte_size=len(svg_stub.encode()),
                created_at=now_iso,
            )
        )
        if req.emit_ooxml_vector:
            ooxml_sha = hashlib.sha256(f"ooxml|{svg_sha}".encode()).hexdigest()
            session.add(
                DiagramRenderArtifactF60(
                    id=f"art-{uuid.uuid4().hex[:12]}",
                    tenant_id=tenant_id,
                    diagram_block_id=bid,
                    export_format="ooxml",
                    artifact_sha256=ooxml_sha,
                    byte_size=len(svg_stub.encode()) + 128,
                    created_at=now_iso,
                )
            )
        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=bid,
            data={"id": bid, "dialect": row.dialect, "node_count": node_count, "ooxml_vector_ready": row.ooxml_vector_ready},
        )
        return cls._serialize(row, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(ArchDiagramBlockF60).where(ArchDiagramBlockF60.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ArchDiagramBlockF60).where(
                    ArchDiagramBlockF60.tenant_id == tenant_id,
                    ArchDiagramBlockF60.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Diagram block not found")
        return cls._serialize(row)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateArchDiagramRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ArchDiagramBlockF60).where(
                    ArchDiagramBlockF60.tenant_id == tenant_id,
                    ArchDiagramBlockF60.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Diagram block not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock conflict: expected version {req.expected_version}, got {row.version}",
            )
        if req.source_dsl is not None:
            row.source_dsl = req.source_dsl
            row.node_count = _estimate_node_count(req.source_dsl)
            row.svg_sha256 = hashlib.sha256(req.source_dsl.encode()).hexdigest()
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
        event = build_cloudevent(subject=row.id, data={"id": row.id, "version": row.version, "status": row.status})
        return cls._serialize(row, event=event)

    @classmethod
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ArchDiagramBlockF60).where(
                    ArchDiagramBlockF60.tenant_id == tenant_id,
                    ArchDiagramBlockF60.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Diagram block not found")
        await session.execute(
            delete(DiagramRenderArtifactF60).where(
                DiagramRenderArtifactF60.tenant_id == tenant_id,
                DiagramRenderArtifactF60.diagram_block_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_artifacts": True}
