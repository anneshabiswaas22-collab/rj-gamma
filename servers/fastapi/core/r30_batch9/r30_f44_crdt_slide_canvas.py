"""Layer 2 production domain engine for R30-F44 (Multi-Player CRDT Slide Canvas & Pins)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f44_crdt_slide_canvas import (
    CrdtCanvasPinF44,
    CrdtSlideDocF44,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.r30.f44.crdt_slide_canvas.v1"
EVENT_TYPE = "com.atelier.r30.multi_player_crdt_slide_canvas_pins.v1"
SYNC_P95_SLA_MS = 40.0
LARGE_DECK_SLIDE_THRESHOLD = 50


class F44DomainError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _signing_secret() -> bytes:
    env_mode = (
        os.getenv("RJ_GAMMA_ENV") or os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or os.getenv("ENV") or ""
    ).strip().lower()
    raw = os.getenv("RJ_GAMMA_F44_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if raw and len(raw.strip()) >= 16:
        return raw.strip().encode()
    if env_mode == "production":
        raise F44DomainError(
            500,
            "R30_F44_SECRET_UNCONFIGURED",
            "RJ_GAMMA_F44_SECRET or RJ_GAMMA_SIGNING_SECRET is required in production.",
        )
    return b"rj-gamma-dev-nonprod-f44-key-32b"


def compute_hmac_checksum(tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(expected: str, tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
    return hmac.compare_digest(expected, actual)


class TenantCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (5 failures within 30s -> 503)."""

    def __init__(self, threshold: int = 5, window_seconds: float = 30.0) -> None:
        self.threshold = threshold
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        q = self._failures[tenant_id]
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        return q

    def is_open(self, tenant_id: str) -> bool:
        return len(self._prune(tenant_id, time.monotonic())) >= self.threshold

    def record_failure(self, tenant_id: str) -> None:
        now = time.monotonic()
        q = self._prune(tenant_id, now)
        q.append(now)

    def reset(self, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._failures.clear()
        else:
            self._failures.pop(tenant_id, None)


class TenantTokenBucketLimiter:
    """Adaptive per-tenant token-bucket rate limiter."""

    def __init__(self, capacity: float = 60.0, refill_per_sec: float = 30.0) -> None:
        self.capacity = float(capacity)
        self.refill_per_sec = float(refill_per_sec)
        self._state: dict[str, tuple[float, float]] = {}

    def allow(self, tenant_id: str) -> bool:
        now = time.monotonic()
        tokens, last = self._state.get(tenant_id, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.refill_per_sec)
        if tokens < 1.0:
            self._state[tenant_id] = (tokens, now)
            return False
        self._state[tenant_id] = (tokens - 1.0, now)
        return True

    def reset(self) -> None:
        self._state.clear()


CIRCUIT_BREAKER = TenantCircuitBreaker()
LIMITER = TenantTokenBucketLimiter()


def merge_vector_clocks(clock_a: dict[str, int], clock_b: dict[str, int]) -> dict[str, int]:
    """Deterministic CRDT vector-clock merge using pointwise max."""
    keys = sorted(set(clock_a.keys()) | set(clock_b.keys()))
    return {k: max(int(clock_a.get(k, 0)), int(clock_b.get(k, 0))) for k in keys}


def validate_layer_dag(layer_dependencies: dict[str, list[str]]) -> list[str]:
    """Validate slide layer dependencies are acyclic using Kahn's algorithm."""
    if not layer_dependencies:
        return []
    nodes: set[str] = set(layer_dependencies.keys())
    for deps in layer_dependencies.values():
        nodes.update(deps)

    in_degree: dict[str, int] = {n: 0 for n in nodes}
    adjacency: dict[str, list[str]] = defaultdict(list)

    for node, deps in layer_dependencies.items():
        for dep in deps:
            adjacency[dep].append(node)
            in_degree[node] += 1

    queue: deque[str] = deque(sorted(n for n, deg in in_degree.items() if deg == 0))
    topo_order: list[str] = []

    while queue:
        current = queue.popleft()
        topo_order.append(current)
        for nxt in sorted(adjacency.get(current, [])):
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(topo_order) != len(nodes):
        raise F44DomainError(
            400,
            "R30_F44_LAYER_DAG_CYCLE",
            "Cyclic dependency detected in slide layer dependencies.",
            {"node_count": len(nodes), "visited_count": len(topo_order)},
        )
    return topo_order


def _validate_pin_coords(x_pos: float, y_pos: float) -> None:
    if not (0.0 <= x_pos <= 100.0 and 0.0 <= y_pos <= 100.0):
        raise F44DomainError(
            400,
            "R30_F44_INVALID_PIN_COORDS",
            "Pin coordinates x_pos and y_pos must be within [0, 100].",
            {"x_pos": x_pos, "y_pos": y_pos},
        )


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f44",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


async def sse_event_stream(
    tenant_id: str,
    items: list[dict[str, Any]],
) -> AsyncGenerator[str, None]:
    """Yield CloudEvents 1.0 SSE frames for a tenant's CRDT slide docs."""
    for item in items:
        event = item.get("cloudevent") or build_cloudevent(
            f"evt-{item['id']}-v{item['version']}",
            tenant_id,
            item["id"],
            {"doc_id": item["id"], "deck_id": item["deck_id"], "status": item["status"]},
        )
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(event)}\n\n"
    if not items:
        heartbeat = build_cloudevent(
            f"evt-heartbeat-{uuid.uuid4().hex[:8]}",
            tenant_id,
            "stream",
            {"status": "READY", "doc_count": 0},
        )
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(heartbeat)}\n\n"


class CanvasPinInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x_pos: float = Field(ge=0.0, le=100.0)
    y_pos: float = Field(ge=0.0, le=100.0)
    comment_text: str = Field(min_length=1, max_length=2000)
    resolved: bool = False


class CrdtSlideDocCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deck_id: str = Field(min_length=1, max_length=128)
    slide_id: str = Field(min_length=1, max_length=128)
    vector_clock: dict[str, int] = Field(default_factory=dict)
    remote_vector_clock: dict[str, int] = Field(default_factory=dict)
    crdt_state: dict[str, Any] = Field(default_factory=dict)
    sync_p95_ms: float = Field(default=12.0, ge=0.0)
    slide_acl_scope: str = Field(default="tenant:editor", min_length=1, max_length=128)
    deck_slide_count: int = Field(default=1, ge=1)
    per_slide_split: bool | None = None
    layer_dependencies: dict[str, list[str]] = Field(default_factory=dict)
    pins: list[CanvasPinInput] = Field(default_factory=list)


class CrdtSlideDocPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["ACTIVE", "LOCKED", "DEGRADED", "ARCHIVED"] | None = None
    vector_clock: dict[str, int] | None = None
    crdt_state: dict[str, Any] | None = None
    sync_p95_ms: float | None = Field(default=None, ge=0.0)
    slide_acl_scope: str | None = Field(default=None, min_length=1, max_length=128)
    per_slide_split: bool | None = None
    layer_dependencies: dict[str, list[str]] | None = None
    add_pins: list[CanvasPinInput] = Field(default_factory=list)
    resolve_pin_ids: list[str] = Field(default_factory=list)


def _serialize_pin(pin: CrdtCanvasPinF44) -> dict[str, Any]:
    return {
        "id": pin.id,
        "doc_id": pin.doc_id,
        "x_pos": pin.x_pos,
        "y_pos": pin.y_pos,
        "comment_text": pin.comment_text,
        "resolved": pin.resolved,
        "author_id": pin.author_id,
        "created_at": pin.created_at,
    }


def _serialize_doc(row: CrdtSlideDocF44, pins: list[CrdtCanvasPinF44]) -> dict[str, Any]:
    vector_clock = json.loads(row.vector_clock_json)
    crdt_state = json.loads(row.crdt_state_json)
    sla_ok = row.sync_p95_ms < SYNC_P95_SLA_MS
    return {
        "schema_version": SCHEMA_VERSION,
        "id": row.id,
        "doc_id": row.id,
        "tenant_id": row.tenant_id,
        "deck_id": row.deck_id,
        "slide_id": row.slide_id,
        "vector_clock": vector_clock,
        "crdt_state": crdt_state,
        "sync_p95_ms": row.sync_p95_ms,
        "sync_sla_target_ms": SYNC_P95_SLA_MS,
        "sync_sla_met": sla_ok,
        "slide_acl_scope": row.slide_acl_scope,
        "per_slide_split": row.per_slide_split,
        "status": row.status,
        "version": row.version,
        "pins": [_serialize_pin(p) for p in pins],
        "audit_checksum": row.audit_checksum,
        "created_by": row.created_by,
        "cloudevent": build_cloudevent(
            f"evt-{row.id}-v{row.version}",
            row.tenant_id,
            row.id,
            {
                "doc_id": row.id,
                "deck_id": row.deck_id,
                "slide_id": row.slide_id,
                "status": row.status,
                "sync_p95_ms": row.sync_p95_ms,
                "sync_sla_met": sla_ok,
                "per_slide_split": row.per_slide_split,
            },
        ),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


class CrdtSlideCanvasService:
    def _enforce_guards(self, tenant_id: str) -> None:
        if not LIMITER.allow(tenant_id):
            raise F44DomainError(429, "R30_F44_RATE_LIMITED", "Per-tenant CRDT canvas rate limit exceeded.")
        if CIRCUIT_BREAKER.is_open(tenant_id):
            raise F44DomainError(
                503,
                "R30_F44_CIRCUIT_OPEN",
                "CRDT canvas circuit breaker is open for this tenant.",
            )

    async def create_doc(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: CrdtSlideDocCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        self._enforce_guards(tenant_id)
        if req.layer_dependencies:
            validate_layer_dag(req.layer_dependencies)
        for pin in req.pins:
            _validate_pin_coords(pin.x_pos, pin.y_pos)

        existing = (
            await session.execute(
                select(CrdtSlideDocF44).where(
                    CrdtSlideDocF44.tenant_id == tenant_id,
                    CrdtSlideDocF44.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            pins = (
                await session.execute(
                    select(CrdtCanvasPinF44).where(
                        CrdtCanvasPinF44.tenant_id == tenant_id,
                        CrdtCanvasPinF44.doc_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_doc(existing, list(pins)), False

        merged_clock = merge_vector_clocks(req.vector_clock, req.remote_vector_clock)
        per_slide_split = (
            req.per_slide_split
            if req.per_slide_split is not None
            else req.deck_slide_count >= LARGE_DECK_SLIDE_THRESHOLD
        )
        status = "ACTIVE" if req.sync_p95_ms < SYNC_P95_SLA_MS else "DEGRADED"
        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        doc_id = f"crdt-{uuid.uuid4().hex[:12]}"

        row = CrdtSlideDocF44(
            id=doc_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            slide_id=req.slide_id,
            vector_clock_json=json.dumps(merged_clock, sort_keys=True),
            crdt_state_json=json.dumps(req.crdt_state, sort_keys=True),
            sync_p95_ms=req.sync_p95_ms,
            slide_acl_scope=req.slide_acl_scope,
            per_slide_split=per_slide_split,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        pin_rows: list[CrdtCanvasPinF44] = []
        for pin in req.pins:
            pin_row = CrdtCanvasPinF44(
                id=f"pin-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                doc_id=doc_id,
                x_pos=pin.x_pos,
                y_pos=pin.y_pos,
                comment_text=pin.comment_text,
                resolved=pin.resolved,
                author_id=actor_id,
                created_at=now_iso,
            )
            session.add(pin_row)
            pin_rows.append(pin_row)

        await session.commit()
        return _serialize_doc(row, pin_rows), True

    async def list_docs(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(select(CrdtSlideDocF44).where(CrdtSlideDocF44.tenant_id == tenant_id))
        ).scalars().all()
        if not rows:
            return []
        doc_ids = [r.id for r in rows]
        all_pins = (
            await session.execute(
                select(CrdtCanvasPinF44).where(
                    CrdtCanvasPinF44.tenant_id == tenant_id,
                    CrdtCanvasPinF44.doc_id.in_(doc_ids),  # type: ignore[attr-defined]
                )
            )
        ).scalars().all()
        pins_by_doc: dict[str, list[CrdtCanvasPinF44]] = defaultdict(list)
        for p in all_pins:
            pins_by_doc[p.doc_id].append(p)
        return [_serialize_doc(r, pins_by_doc.get(r.id, [])) for r in rows]

    async def get_doc(self, session: AsyncSession, *, tenant_id: str, doc_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(CrdtSlideDocF44).where(
                    CrdtSlideDocF44.id == doc_id,
                    CrdtSlideDocF44.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F44DomainError(404, "R30_F44_NOT_FOUND", f"CRDT slide doc '{doc_id}' not found.")
        pins = (
            await session.execute(
                select(CrdtCanvasPinF44).where(
                    CrdtCanvasPinF44.tenant_id == tenant_id,
                    CrdtCanvasPinF44.doc_id == doc_id,
                )
            )
        ).scalars().all()
        return _serialize_doc(row, list(pins))

    async def patch_doc(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        actor_id: str,
        doc_id: str,
        req: CrdtSlideDocPatchRequest,
    ) -> dict[str, Any]:
        self._enforce_guards(tenant_id)
        if req.layer_dependencies is not None:
            validate_layer_dag(req.layer_dependencies)
        for pin in req.add_pins:
            _validate_pin_coords(pin.x_pos, pin.y_pos)

        row = (
            await session.execute(
                select(CrdtSlideDocF44).where(
                    CrdtSlideDocF44.id == doc_id,
                    CrdtSlideDocF44.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F44DomainError(404, "R30_F44_NOT_FOUND", f"CRDT slide doc '{doc_id}' not found.")
        if row.version != req.expected_version:
            raise F44DomainError(
                409,
                "R30_F44_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
            )

        if req.vector_clock is not None:
            current_clock = json.loads(row.vector_clock_json)
            row.vector_clock_json = json.dumps(merge_vector_clocks(current_clock, req.vector_clock), sort_keys=True)
        if req.crdt_state is not None:
            current_state = json.loads(row.crdt_state_json)
            current_state.update(req.crdt_state)
            row.crdt_state_json = json.dumps(current_state, sort_keys=True)
        if req.sync_p95_ms is not None:
            row.sync_p95_ms = req.sync_p95_ms
        if req.slide_acl_scope is not None:
            row.slide_acl_scope = req.slide_acl_scope
        if req.per_slide_split is not None:
            row.per_slide_split = req.per_slide_split
        if req.status is not None:
            row.status = req.status

        now_iso = datetime.now(UTC).isoformat()
        for pin in req.add_pins:
            session.add(
                CrdtCanvasPinF44(
                    id=f"pin-{uuid.uuid4().hex[:12]}",
                    tenant_id=tenant_id,
                    doc_id=doc_id,
                    x_pos=pin.x_pos,
                    y_pos=pin.y_pos,
                    comment_text=pin.comment_text,
                    resolved=pin.resolved,
                    author_id=actor_id,
                    created_at=now_iso,
                )
            )
        if req.resolve_pin_ids:
            existing_pins = (
                await session.execute(
                    select(CrdtCanvasPinF44).where(
                        CrdtCanvasPinF44.tenant_id == tenant_id,
                        CrdtCanvasPinF44.doc_id == doc_id,
                        CrdtCanvasPinF44.id.in_(req.resolve_pin_ids),  # type: ignore[attr-defined]
                    )
                )
            ).scalars().all()
            for ep in existing_pins:
                ep.resolved = True
                session.add(ep)

        row.version += 1
        row.updated_at = now_iso
        row.audit_checksum = compute_hmac_checksum(tenant_id, row.idempotency_key, row.status, row.payload_hash)
        session.add(row)
        await session.commit()
        return await self.get_doc(session, tenant_id=tenant_id, doc_id=doc_id)

    async def delete_doc(self, session: AsyncSession, *, tenant_id: str, doc_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(CrdtSlideDocF44).where(
                    CrdtSlideDocF44.id == doc_id,
                    CrdtSlideDocF44.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F44DomainError(404, "R30_F44_NOT_FOUND", f"CRDT slide doc '{doc_id}' not found.")
        await session.execute(
            delete(CrdtCanvasPinF44).where(
                CrdtCanvasPinF44.tenant_id == tenant_id,
                CrdtCanvasPinF44.doc_id == doc_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "doc_id": doc_id, "schema_version": SCHEMA_VERSION}
