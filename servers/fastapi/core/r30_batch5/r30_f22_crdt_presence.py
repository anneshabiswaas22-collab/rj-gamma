"""Layer 2 core domain service for R30-F22 (R11 CRDT Multiplayer Co-Editing & Presence).

Implements:
- Deterministic Lamport-clock Last-Write-Wins (LWW) CRDT state merge engine
  (higher `lamport_ts` wins; ties broken deterministically by lexicographical `actor_id`).
- Live peer presence cursor registry (thread-safe in-memory view + DB-persisted state).
- Sub-25ms convergence SLA verification.
- Idempotent session creation, optimistic locking, tenant isolation, HMAC-SHA256
  audit checksums, rate limiting, circuit breaker, and CloudEvents 1.0 envelopes.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f22_crdt_presence import (
    RjGammaCrdtOpF22,
    RjGammaCrdtSessionF22,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

EVENT_TYPE = "com.atelier.r30.r11_crdt_multiplayer_co_editing_presence.v1"
SCHEMA_VERSION = "contracts.crdt.yjs.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r11-crdt-multiplayer-co-editing-presence"

CONVERGENCE_SLA_MS = 25.0

SessionStatus = Literal["ACTIVE", "LOCKED", "CLOSED", "DELETED"]

F22_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F22_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)


class F22DomainError(Exception):
    """Structured domain error for R30-F22."""

    def __init__(
        self,
        http_status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.details = details or {}


class PresenceCursor(BaseModel):
    """Peer cursor presence update attached to a CRDT operation or session patch."""

    model_config = ConfigDict(extra="forbid")

    cursor_path: str = Field(min_length=1, max_length=256)
    selection_start: int = Field(default=0, ge=0)
    selection_end: int = Field(default=0, ge=0)
    display_name: str | None = Field(default=None, max_length=128)


class CrdtSessionCreateRequest(BaseModel):
    """Validated request body for creating a CRDT multiplayer session."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    initial_state: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CrdtSessionPatchRequest(BaseModel):
    """Validated request body for optimistic-locked session updates."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["ACTIVE", "LOCKED", "CLOSED"] | None = None
    presence: PresenceCursor | None = None
    metadata: dict[str, Any] | None = None


class CrdtApplyOpRequest(BaseModel):
    """Validated request body for applying a Lamport-clock LWW CRDT operation."""

    model_config = ConfigDict(extra="forbid")

    field_path: str = Field(min_length=1, max_length=256)
    value: Any
    lamport_ts: int | None = Field(default=None, ge=0)
    actor_id: str | None = Field(default=None, min_length=1, max_length=128)
    presence: PresenceCursor | None = None


class PresenceCursorRegistry:
    """Thread-safe in-memory live peer presence cursor registry scoped by tenant and session."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cursors: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}

    def update(
        self,
        tenant_id: str,
        session_id: str,
        actor_id: str,
        cursor: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        key = (tenant_id, session_id)
        with self._lock:
            session_map = self._cursors.setdefault(key, {})
            session_map[actor_id] = dict(cursor)
            return {k: dict(v) for k, v in session_map.items()}

    def snapshot(self, tenant_id: str, session_id: str) -> dict[str, dict[str, Any]]:
        key = (tenant_id, session_id)
        with self._lock:
            session_map = self._cursors.get(key, {})
            return {k: dict(v) for k, v in session_map.items()}

    def remove_session(self, tenant_id: str, session_id: str) -> None:
        with self._lock:
            self._cursors.pop((tenant_id, session_id), None)

    def reset(self) -> None:
        with self._lock:
            self._cursors.clear()


PRESENCE_REGISTRY = PresenceCursorRegistry()


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _compute_request_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


def _compute_audit_checksum(
    *,
    session_id: str,
    tenant_id: str,
    status: str,
    version: int,
    document_id: str,
    lamport_clock: int,
    payload_json: str,
) -> str:
    secret = get_validated_signing_secret(
        "RJ_GAMMA_CRDT_SIGNING_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )
    material = _canonical_json(
        {
            "id": session_id,
            "tenant_id": tenant_id,
            "status": status,
            "version": version,
            "document_id": document_id,
            "lamport_clock": lamport_clock,
            "payload_json": payload_json,
        }
    )
    return hmac.new(secret, material.encode(), hashlib.sha256).hexdigest()


def should_apply_lww(
    *,
    incoming_ts: int,
    incoming_actor: str,
    current_ts: int,
    current_actor: str,
) -> bool:
    """Return True if incoming op wins LWW tie-breaking over current register state.

    Higher `lamport_ts` wins; exact ties are broken deterministically by
    lexicographically greater `actor_id`.
    """
    return (incoming_ts, incoming_actor) > (current_ts, current_actor)


def merge_lww_ops(
    ops: list[dict[str, Any]],
    initial_state: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], int]:
    """Deterministically merge an unordered batch of CRDT ops via Lamport LWW.

    Returns `(merged_state, registers, max_lamport_clock)`.
    """
    state: dict[str, Any] = dict(initial_state or {})
    registers: dict[str, dict[str, Any]] = {
        path: {"lamport_ts": 0, "actor_id": "", "value": value}
        for path, value in state.items()
    }
    max_clock = 0

    for op in ops:
        field_path = str(op["field_path"])
        lamport_ts = int(op["lamport_ts"])
        actor_id = str(op["actor_id"])
        value = op["value"]
        max_clock = max(max_clock, lamport_ts)

        current = registers.get(field_path)
        if current is None or should_apply_lww(
            incoming_ts=lamport_ts,
            incoming_actor=actor_id,
            current_ts=int(current["lamport_ts"]),
            current_actor=str(current["actor_id"]),
        ):
            registers[field_path] = {
                "lamport_ts": lamport_ts,
                "actor_id": actor_id,
                "value": value,
            }
            state[field_path] = value

    return state, registers, max_clock


class CrdtPresenceService:
    """Async domain service for R30-F22 CRDT sessions, LWW op merging, and peer presence."""

    def _serialize_session(
        self,
        row: RjGammaCrdtSessionF22,
        *,
        convergence_ms: float = 0.0,
        op_count: int = 0,
    ) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        expected_checksum = _compute_audit_checksum(
            session_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            document_id=row.document_id,
            lamport_clock=row.lamport_clock,
            payload_json=row.payload_json,
        )
        checksum_valid = hmac.compare_digest(expected_checksum, row.audit_checksum)
        presence_map: dict[str, dict[str, Any]] = dict(payload.get("presence", {}))
        live_map = PRESENCE_REGISTRY.snapshot(row.tenant_id, row.id)
        for actor_id, cursor in live_map.items():
            existing = presence_map.get(actor_id)
            if existing is None or cursor.get("lamport_ts", 0) >= existing.get("lamport_ts", 0):
                presence_map[actor_id] = cursor

        state = payload.get("state", {})
        registers = payload.get("registers", {})
        rounded_ms = round(convergence_ms, 3)
        sla_ok = convergence_ms < CONVERGENCE_SLA_MS

        data = {
            "session_id": row.id,
            "tenant_id": row.tenant_id,
            "document_id": row.document_id,
            "status": row.status,
            "version": row.version,
            "lamport_clock": row.lamport_clock,
            "state": state,
            "registers": registers,
            "presence": presence_map,
            "metadata": payload.get("metadata", {}),
            "op_count": op_count,
            "convergence_ms": rounded_ms,
            "convergence_sla_ms": CONVERGENCE_SLA_MS,
            "convergence_sla_ok": sla_ok,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": checksum_valid,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=row.id,
            tenant_id=row.tenant_id,
            data={
                "schema_version": SCHEMA_VERSION,
                "session_id": row.id,
                "document_id": row.document_id,
                "status": row.status,
                "version": row.version,
                "lamport_clock": row.lamport_clock,
                "op_count": op_count,
                "convergence_ms": rounded_ms,
                "convergence_sla_ok": sla_ok,
            },
        )
        return {
            "schema_version": SCHEMA_VERSION,
            **data,
            "cloudevent": cloudevent,
        }

    async def _load_session_row(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        session_id: str,
        allow_deleted: bool = False,
    ) -> RjGammaCrdtSessionF22:
        stmt = select(RjGammaCrdtSessionF22).where(
            RjGammaCrdtSessionF22.id == session_id,
            RjGammaCrdtSessionF22.tenant_id == tenant_id,
        )
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None or (row.status == "DELETED" and not allow_deleted):
            raise F22DomainError(
                404,
                "R30_SESSION_NOT_FOUND",
                f"CRDT session '{session_id}' was not found for this tenant.",
            )
        return row

    async def _list_op_rows(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        session_id: str,
    ) -> list[RjGammaCrdtOpF22]:
        stmt = (
            select(RjGammaCrdtOpF22)
            .where(
                RjGammaCrdtOpF22.session_id == session_id,
                RjGammaCrdtOpF22.tenant_id == tenant_id,
            )
            .order_by(RjGammaCrdtOpF22.lamport_ts, RjGammaCrdtOpF22.actor_id, RjGammaCrdtOpF22.id)
        )
        return list((await session.execute(stmt)).scalars().all())

    def _check_circuit_breaker(self, tenant_id: str) -> None:
        if F22_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F22DomainError(
                503,
                "R30_CIRCUIT_OPEN",
                "CRDT presence circuit breaker is open for this tenant.",
            )

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: CrdtSessionCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        self._check_circuit_breaker(tenant_id)
        t0 = time.perf_counter()
        req_hash = _compute_request_hash(req.model_dump(mode="json"))

        stmt = select(RjGammaCrdtSessionF22).where(
            RjGammaCrdtSessionF22.tenant_id == tenant_id,
            RjGammaCrdtSessionF22.idempotency_key == idempotency_key,
        )
        existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            if existing.request_hash != req_hash:
                raise F22DomainError(
                    409,
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key was already used with a different request payload.",
                )
            ops = await self._list_op_rows(session, tenant_id=tenant_id, session_id=existing.id)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            F22_CIRCUIT_BREAKER.record_success(tenant_id)
            return self._serialize_session(existing, convergence_ms=elapsed_ms, op_count=len(ops)), False

        session_id = f"crdt_{uuid.uuid4().hex[:24]}"
        now_iso = _utc_now_iso()
        initial_registers = {
            path: {"lamport_ts": 0, "actor_id": actor_id, "value": val}
            for path, val in req.initial_state.items()
        }
        payload = {
            "initial_state": dict(req.initial_state),
            "state": dict(req.initial_state),
            "registers": initial_registers,
            "presence": {},
            "metadata": dict(req.metadata),
        }
        payload_json = _canonical_json(payload)
        checksum = _compute_audit_checksum(
            session_id=session_id,
            tenant_id=tenant_id,
            status="ACTIVE",
            version=1,
            document_id=req.document_id,
            lamport_clock=0,
            payload_json=payload_json,
        )
        row = RjGammaCrdtSessionF22(
            id=session_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status="ACTIVE",
            version=1,
            document_id=req.document_id,
            lamport_clock=0,
            payload_json=payload_json,
            audit_checksum=checksum,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        F22_CIRCUIT_BREAKER.record_success(tenant_id)
        return self._serialize_session(row, convergence_ms=elapsed_ms, op_count=0), True

    async def list_sessions(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        stmt = (
            select(RjGammaCrdtSessionF22)
            .where(
                RjGammaCrdtSessionF22.tenant_id == tenant_id,
                RjGammaCrdtSessionF22.status != "DELETED",
            )
            .order_by(RjGammaCrdtSessionF22.created_at.desc())
        )
        rows = list((await session.execute(stmt)).scalars().all())
        results: list[dict[str, Any]] = []
        for row in rows:
            ops = await self._list_op_rows(session, tenant_id=tenant_id, session_id=row.id)
            results.append(self._serialize_session(row, op_count=len(ops)))
        return results

    async def get_session(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        session_id: str,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        row = await self._load_session_row(session, tenant_id=tenant_id, session_id=session_id)
        ops = await self._list_op_rows(session, tenant_id=tenant_id, session_id=row.id)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return self._serialize_session(row, convergence_ms=elapsed_ms, op_count=len(ops))

    async def patch_session(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        session_id: str,
        req: CrdtSessionPatchRequest,
    ) -> dict[str, Any]:
        self._check_circuit_breaker(tenant_id)
        t0 = time.perf_counter()
        row = await self._load_session_row(session, tenant_id=tenant_id, session_id=session_id)
        if row.version != req.expected_version:
            raise F22DomainError(
                409,
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, current version is {row.version}.",
            )

        payload = json.loads(row.payload_json)
        if req.status is not None:
            row.status = req.status
        if req.metadata is not None:
            payload["metadata"] = {**payload.get("metadata", {}), **req.metadata}
        if req.presence is not None:
            cursor_entry = {
                "actor_id": actor_id,
                "cursor_path": req.presence.cursor_path,
                "selection_start": req.presence.selection_start,
                "selection_end": req.presence.selection_end,
                "display_name": req.presence.display_name or actor_id,
                "lamport_ts": row.lamport_clock,
                "updated_at": _utc_now_iso(),
            }
            payload.setdefault("presence", {})[actor_id] = cursor_entry
            PRESENCE_REGISTRY.update(tenant_id, row.id, actor_id, cursor_entry)

        row.version += 1
        row.payload_json = _canonical_json(payload)
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            session_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            document_id=row.document_id,
            lamport_clock=row.lamport_clock,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

        ops = await self._list_op_rows(session, tenant_id=tenant_id, session_id=row.id)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        F22_CIRCUIT_BREAKER.record_success(tenant_id)
        return self._serialize_session(row, convergence_ms=elapsed_ms, op_count=len(ops))

    async def apply_op(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        default_actor_id: str,
        session_id: str,
        req: CrdtApplyOpRequest,
    ) -> dict[str, Any]:
        self._check_circuit_breaker(tenant_id)
        t0 = time.perf_counter()
        row = await self._load_session_row(session, tenant_id=tenant_id, session_id=session_id)
        if row.status != "ACTIVE":
            raise F22DomainError(
                409,
                "R30_SESSION_NOT_ACTIVE",
                f"Cannot apply CRDT op while session status is '{row.status}'.",
            )

        effective_actor = (req.actor_id or default_actor_id).strip()
        effective_ts = row.lamport_clock + 1 if req.lamport_ts is None else req.lamport_ts
        now_iso = _utc_now_iso()

        op_row = RjGammaCrdtOpF22(
            id=f"op_{uuid.uuid4().hex[:24]}",
            session_id=row.id,
            tenant_id=tenant_id,
            actor_id=effective_actor,
            field_path=req.field_path,
            lamport_ts=effective_ts,
            op_value_json=_canonical_json(req.value),
            created_at=now_iso,
        )
        session.add(op_row)

        payload = json.loads(row.payload_json)
        registers: dict[str, dict[str, Any]] = dict(payload.get("registers", {}))
        state: dict[str, Any] = dict(payload.get("state", {}))

        current_reg = registers.get(req.field_path)
        applied = current_reg is None or should_apply_lww(
            incoming_ts=effective_ts,
            incoming_actor=effective_actor,
            current_ts=int(current_reg["lamport_ts"]),
            current_actor=str(current_reg["actor_id"]),
        )
        if applied:
            registers[req.field_path] = {
                "lamport_ts": effective_ts,
                "actor_id": effective_actor,
                "value": req.value,
            }
            state[req.field_path] = req.value

        row.lamport_clock = max(row.lamport_clock, effective_ts)
        payload["registers"] = registers
        payload["state"] = state

        if req.presence is not None:
            cursor_entry = {
                "actor_id": effective_actor,
                "cursor_path": req.presence.cursor_path,
                "selection_start": req.presence.selection_start,
                "selection_end": req.presence.selection_end,
                "display_name": req.presence.display_name or effective_actor,
                "lamport_ts": effective_ts,
                "updated_at": now_iso,
            }
            payload.setdefault("presence", {})[effective_actor] = cursor_entry
            PRESENCE_REGISTRY.update(tenant_id, row.id, effective_actor, cursor_entry)

        row.version += 1
        row.payload_json = _canonical_json(payload)
        row.updated_at = now_iso
        row.audit_checksum = _compute_audit_checksum(
            session_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            document_id=row.document_id,
            lamport_clock=row.lamport_clock,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

        ops = await self._list_op_rows(session, tenant_id=tenant_id, session_id=row.id)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        F22_CIRCUIT_BREAKER.record_success(tenant_id)

        serialized = self._serialize_session(row, convergence_ms=elapsed_ms, op_count=len(ops))
        winner = registers[req.field_path]
        return {
            **serialized,
            "op": {
                "op_id": op_row.id,
                "field_path": req.field_path,
                "actor_id": effective_actor,
                "lamport_ts": effective_ts,
                "applied": applied,
                "winner_actor_id": winner["actor_id"],
                "winner_lamport_ts": winner["lamport_ts"],
            },
        }

    async def delete_session(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        session_id: str,
    ) -> dict[str, Any]:
        row = await self._load_session_row(session, tenant_id=tenant_id, session_id=session_id)
        ops = await self._list_op_rows(session, tenant_id=tenant_id, session_id=row.id)
        row.status = "DELETED"
        row.version += 1
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            session_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            document_id=row.document_id,
            lamport_clock=row.lamport_clock,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        PRESENCE_REGISTRY.remove_session(tenant_id, row.id)

        return {
            "schema_version": SCHEMA_VERSION,
            "session_id": row.id,
            "status": row.status,
            "version": row.version,
            "op_log_preserved": True,
            "op_count": len(ops),
            "deleted": True,
        }
