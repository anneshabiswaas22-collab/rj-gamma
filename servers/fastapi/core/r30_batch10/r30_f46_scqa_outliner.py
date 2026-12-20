"""Core production service for R30-F46 (Executive Narrative & SCQA Pyramid Outliner)."""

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
from models.sql.r30_f46_scqa_outliner import ScqaOutlineF46, ScqaOutlineNodeF46
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.executive_narrative_scqa_pyramid_outliner.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f46"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f46-signing-secret"

DeckMode = Literal["scqa_minto", "board_memo", "sales_pitch", "freeform"]
ScqaPillar = Literal["situation", "complication", "question", "answer"]
OutlineStatus = Literal["draft", "scored", "approved", "archived"]

_VERB_LEAD_RE = re.compile(r"^[A-Za-z][A-Za-z'-]{1,}\s+.+")


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F46_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F46")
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
            raise HTTPException(status_code=503, detail="R30-F46 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F46 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic SCQA outline dependency graph detected")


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


class OutlineNodeSpec(BaseModel):
    node_key: str = Field(min_length=1, max_length=64)
    parent_key: str | None = Field(default=None, max_length=64)
    action_title: str = Field(min_length=1, max_length=512)
    pillar: ScqaPillar = "answer"


class CreateScqaOutlineRequest(BaseModel):
    deck_title: str = Field(min_length=1, max_length=256)
    deck_mode: DeckMode = "scqa_minto"
    situation: str = ""
    complication: str = ""
    question: str = ""
    answer: str = ""
    action_titles: list[str] = Field(default_factory=list)
    nodes: list[OutlineNodeSpec] = Field(default_factory=list)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateScqaOutlineRequest(BaseModel):
    expected_version: int = Field(ge=1)
    deck_title: str | None = Field(default=None, min_length=1, max_length=256)
    deck_mode: DeckMode | None = None
    situation: str | None = None
    complication: str | None = None
    question: str | None = None
    answer: str | None = None
    action_titles: list[str] | None = None
    nodes: list[OutlineNodeSpec] | None = None
    status: OutlineStatus | None = None


def _is_action_title(headline: str) -> bool:
    """Validate non-empty verb-led headline discipline (at least two words starting with a letter)."""
    cleaned = headline.strip()
    return bool(cleaned and _VERB_LEAD_RE.match(cleaned))


def _normalize_and_score_outline(
    situation: str,
    complication: str,
    question: str,
    answer: str,
    action_titles: list[str],
    nodes: list[OutlineNodeSpec],
) -> tuple[list[str], float, str]:
    """Validate SCQA/Minto action-title discipline and compute acceptance_score_pct."""
    for node in nodes:
        if not node.action_title.strip():
            raise HTTPException(status_code=400, detail=f"Node '{node.node_key}' requires a non-empty action_title")

    node_keys = [n.node_key for n in nodes]
    node_edges = [(n.parent_key, n.node_key) for n in nodes if n.parent_key is not None]
    if node_keys or node_edges:
        validate_dag_acyclic(node_keys, node_edges)

    combined_titles = [t.strip() for t in action_titles if t.strip()]
    for node in nodes:
        title = node.action_title.strip()
        if title and title not in combined_titles:
            combined_titles.append(title)

    pillars = [situation.strip(), complication.strip(), question.strip(), answer.strip()]
    filled_pillars = sum(1 for p in pillars if p)
    pillar_score = (filled_pillars / 4.0) * 60.0

    valid_titles = sum(1 for t in combined_titles if _is_action_title(t))
    if combined_titles:
        title_score = (valid_titles / len(combined_titles)) * 30.0
    else:
        title_score = 0.0

    dag_bonus = 10.0 if (nodes or valid_titles >= 2) else 0.0
    acceptance_score = round(min(100.0, pillar_score + title_score + dag_bonus), 2)
    status = "scored" if acceptance_score >= 85.0 else "draft"
    return combined_titles, acceptance_score, status


class ScqaOutlinerService:
    """Async SQLModel service for R30-F46 Executive Narrative & SCQA Pyramid Outliner."""

    @staticmethod
    def _serialize(
        row: ScqaOutlineF46,
        nodes: list[ScqaOutlineNodeF46] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_title": row.deck_title,
            "deck_mode": row.deck_mode,
            "situation": row.situation,
            "complication": row.complication,
            "question": row.question,
            "answer": row.answer,
            "action_titles": json.loads(row.action_titles_json),
            "acceptance_score_pct": row.acceptance_score_pct,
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
        if nodes is not None:
            payload["nodes"] = [
                {
                    "id": n.id,
                    "node_key": n.node_key,
                    "parent_key": n.parent_key,
                    "action_title": n.action_title,
                    "pillar": n.pillar,
                    "created_at": n.created_at,
                }
                for n in nodes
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
        req: CreateScqaOutlineRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(ScqaOutlineF46).where(
                    ScqaOutlineF46.tenant_id == tenant_id,
                    ScqaOutlineF46.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing_nodes = (
                await session.execute(
                    select(ScqaOutlineNodeF46).where(
                        ScqaOutlineNodeF46.tenant_id == tenant_id,
                        ScqaOutlineNodeF46.outline_id == existing.id,
                    )
                )
            ).scalars().all()
            return cls._serialize(existing, nodes=list(existing_nodes)), False

        action_titles, acceptance_score, status = _normalize_and_score_outline(
            req.situation,
            req.complication,
            req.question,
            req.answer,
            req.action_titles,
            req.nodes,
        )

        canonical = json.dumps(
            {
                "deck_title": req.deck_title,
                "deck_mode": req.deck_mode,
                "situation": req.situation,
                "complication": req.complication,
                "question": req.question,
                "answer": req.answer,
                "action_titles": action_titles,
                "nodes": [n.model_dump() for n in req.nodes],
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        oid = f"scqa-{uuid.uuid4().hex[:12]}"

        row = ScqaOutlineF46(
            id=oid,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_title=req.deck_title,
            deck_mode=req.deck_mode,
            situation=req.situation,
            complication=req.complication,
            question=req.question,
            answer=req.answer,
            action_titles_json=json.dumps(action_titles, sort_keys=True),
            acceptance_score_pct=acceptance_score,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        node_rows = [
            ScqaOutlineNodeF46(
                id=f"nd-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                outline_id=oid,
                node_key=n.node_key,
                parent_key=n.parent_key,
                action_title=n.action_title.strip(),
                pillar=n.pillar,
                created_at=now_iso,
            )
            for n in req.nodes
        ]
        session.add(row)
        for nr in node_rows:
            session.add(nr)
        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=oid,
            data={
                "id": oid,
                "deck_title": row.deck_title,
                "deck_mode": row.deck_mode,
                "acceptance_score_pct": acceptance_score,
                "node_count": len(node_rows),
            },
        )
        return cls._serialize(row, nodes=node_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(ScqaOutlineF46).where(ScqaOutlineF46.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ScqaOutlineF46).where(
                    ScqaOutlineF46.tenant_id == tenant_id,
                    ScqaOutlineF46.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="SCQA outline not found")
        nodes = (
            await session.execute(
                select(ScqaOutlineNodeF46).where(
                    ScqaOutlineNodeF46.tenant_id == tenant_id,
                    ScqaOutlineNodeF46.outline_id == item_id,
                )
            )
        ).scalars().all()
        return cls._serialize(row, nodes=list(nodes))

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateScqaOutlineRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ScqaOutlineF46).where(
                    ScqaOutlineF46.tenant_id == tenant_id,
                    ScqaOutlineF46.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="SCQA outline not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock conflict: expected version {req.expected_version}, got {row.version}",
            )

        if req.deck_title is not None:
            row.deck_title = req.deck_title
        if req.deck_mode is not None:
            row.deck_mode = req.deck_mode
        if req.situation is not None:
            row.situation = req.situation
        if req.complication is not None:
            row.complication = req.complication
        if req.question is not None:
            row.question = req.question
        if req.answer is not None:
            row.answer = req.answer

        current_nodes = (
            await session.execute(
                select(ScqaOutlineNodeF46).where(
                    ScqaOutlineNodeF46.tenant_id == tenant_id,
                    ScqaOutlineNodeF46.outline_id == item_id,
                )
            )
        ).scalars().all()

        if req.nodes is not None:
            node_specs = req.nodes
        else:
            node_specs = [
                OutlineNodeSpec(
                    node_key=n.node_key,
                    parent_key=n.parent_key,
                    action_title=n.action_title,
                    pillar=n.pillar,  # type: ignore[arg-type]
                )
                for n in current_nodes
            ]

        titles_input = req.action_titles if req.action_titles is not None else json.loads(row.action_titles_json)
        action_titles, acceptance_score, computed_status = _normalize_and_score_outline(
            row.situation,
            row.complication,
            row.question,
            row.answer,
            titles_input,
            node_specs,
        )
        row.action_titles_json = json.dumps(action_titles, sort_keys=True)
        row.acceptance_score_pct = acceptance_score
        row.status = req.status if req.status is not None else computed_status

        now_iso = datetime.now(UTC).isoformat()
        if req.nodes is not None:
            await session.execute(
                delete(ScqaOutlineNodeF46).where(
                    ScqaOutlineNodeF46.tenant_id == tenant_id,
                    ScqaOutlineNodeF46.outline_id == item_id,
                )
            )
            current_nodes = [
                ScqaOutlineNodeF46(
                    id=f"nd-{uuid.uuid4().hex[:12]}",
                    tenant_id=tenant_id,
                    outline_id=item_id,
                    node_key=n.node_key,
                    parent_key=n.parent_key,
                    action_title=n.action_title.strip(),
                    pillar=n.pillar,
                    created_at=now_iso,
                )
                for n in req.nodes
            ]
            for nr in current_nodes:
                session.add(nr)

        canonical = json.dumps(
            {
                "deck_title": row.deck_title,
                "deck_mode": row.deck_mode,
                "situation": row.situation,
                "complication": row.complication,
                "question": row.question,
                "answer": row.answer,
                "action_titles": action_titles,
                "nodes": [n.model_dump() for n in node_specs],
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.version += 1
        row.updated_at = now_iso
        row.audit_checksum = compute_hmac_checksum(
            tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        event = build_cloudevent(
            subject=row.id,
            data={"id": row.id, "version": row.version, "status": row.status, "acceptance_score_pct": acceptance_score},
        )
        return cls._serialize(row, nodes=list(current_nodes), event=event)

    @classmethod
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(ScqaOutlineF46).where(
                    ScqaOutlineF46.tenant_id == tenant_id,
                    ScqaOutlineF46.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="SCQA outline not found")
        await session.execute(
            delete(ScqaOutlineNodeF46).where(
                ScqaOutlineNodeF46.tenant_id == tenant_id,
                ScqaOutlineNodeF46.outline_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_nodes": True}
