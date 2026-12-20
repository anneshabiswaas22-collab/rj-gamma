"""Core domain logic for Feature R30-F03 (Live R37 SQL Chart & KPI Data Binding).

Provides:
- Strict Pydantic v2 schemas (`extra="forbid"`) with read-only SELECT-only SQL validation.
- Real HMAC-SHA256 audit checksum chain with constant-time verification.
- Conflict-free delta reconciliation ordered by Lamport clocks + deterministic compaction.
- Per-tenant degraded-mode isolation (`set[str]`) with `<500ms` cached snapshot fallback.
- Optimistic locking (`expected_version` check -> 409 `R30_VERSION_CONFLICT`).
- Server-measured `latency_ms` via `time.perf_counter()`.
- Cascading delete across state, delta snapshots, and in-memory cache (no resurrection).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from models.sql.r30_f03_live_binding import RjGammaCoreF03Delta, RjGammaCoreF03State
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlmodel import SQLModel

from core.r30_batch1.r30_runtime_controls import get_validated_signing_secret

_FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|EXEC|EXECUTE|"
    r"CREATE|REPLACE|GRANT|REVOKE|MERGE|ATTACH|DETACH|PRAGMA|CALL"
    r")\b",
    re.IGNORECASE,
)

_SQL_COMMENT_PATTERN = re.compile(r"(--|/\*|\*/)")

# Per-tenant degraded mode isolation (NEVER a global boolean singleton).
_DEGRADED_TENANTS: set[str] = set()

# Per-tenant deterministic snapshot cache: tenant_id -> {binding_id -> snapshot_dict}.
_TENANT_SNAPSHOT_CACHE: dict[str, dict[str, dict[str, Any]]] = {}


class LiveBindingError(Exception):
    """Structured domain exception mapped to HTTP JSON error responses."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        correlation_id: str = "corr_r30_f03",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.correlation_id = correlation_id
        self.retryable = retryable

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "http_status": self.status_code,
            "retryable": self.retryable,
            "correlation_id": self.correlation_id,
        }


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _get_audit_secret() -> bytes:
    return get_validated_signing_secret("RJ_GAMMA_F03_AUDIT_SECRET", "RJ_GAMMA_SIGNING_SECRET", "AUTH_SECRET_KEY")


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def validate_readonly_select_sql(sql: str) -> str:
    """Enforce strict read-only SELECT-only SQL with zero DDL/DML/semicolons."""
    cleaned = sql.strip()
    if not cleaned:
        raise ValueError("SQL query must not be empty.")
    if ";" in cleaned:
        raise ValueError("Semicolons and multi-statement SQL are forbidden.")
    if _SQL_COMMENT_PATTERN.search(cleaned):
        raise ValueError("SQL comments are forbidden in live binding queries.")
    if not re.match(r"^SELECT\b", cleaned, re.IGNORECASE):
        raise ValueError("Only read-only SELECT statements are permitted.")
    match = _FORBIDDEN_SQL_PATTERN.search(cleaned)
    if match is not None:
        raise ValueError(f"Forbidden SQL keyword detected: {match.group(1).upper()}.")
    return cleaned


class SqlQueryBindingSpec(BaseModel):
    """Validated read-only SQL binding specification for charts and KPIs."""

    model_config = ConfigDict(extra="forbid")

    query_name: str = Field(min_length=1, max_length=128)
    sql: str = Field(min_length=1, max_length=4096)
    chart_type: str = Field(default="kpi", min_length=1, max_length=64)
    kpi_metric: str | None = Field(default=None, max_length=128)
    refresh_interval_seconds: int = Field(default=60, ge=5, le=86400)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("sql")
    @classmethod
    def _validate_sql(cls, value: str) -> str:
        return validate_readonly_select_sql(value)


class DeltaPatchRequest(BaseModel):
    """Optimistically locked Lamport-clock delta update request."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    lamport_clock: int = Field(ge=1)
    delta: dict[str, Any]

    @field_validator("delta")
    @classmethod
    def _validate_delta(cls, value: dict[str, Any]) -> dict[str, Any]:
        if "sql" in value and isinstance(value["sql"], str):
            value = dict(value)
            value["sql"] = validate_readonly_select_sql(value["sql"])
        return value


class LiveBindingCreateRequest(BaseModel):
    """Request payload for creating a live SQL chart/KPI data binding."""

    model_config = ConfigDict(extra="forbid")

    spec: SqlQueryBindingSpec
    correlation_id: str | None = Field(default=None, max_length=128)


class LiveBindingResponse(BaseModel):
    """Serialized response payload for a live SQL chart/KPI data binding."""

    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    idempotency_key: str
    status: str
    version: int
    lamport_clock: int
    spec: dict[str, Any]
    state: dict[str, Any]
    payload_hash: str
    audit_checksum: str
    degraded_fallback_used: bool
    latency_ms: float
    created_at: str
    updated_at: str
    correlation_id: str


def compute_payload_hash(payload: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 hex digest over canonical JSON."""
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def compute_audit_checksum(
    *,
    prev_checksum: str,
    tenant_id: str,
    binding_id: str,
    version: int,
    lamport_clock: int,
    payload_hash: str,
    secret: bytes | None = None,
) -> str:
    """Compute real HMAC-SHA256 audit chain link."""
    message = _canonical_json(
        {
            "prev_checksum": prev_checksum,
            "tenant_id": tenant_id,
            "binding_id": binding_id,
            "version": version,
            "lamport_clock": lamport_clock,
            "payload_hash": payload_hash,
        }
    ).encode("utf-8")
    return hmac.new(secret or _get_audit_secret(), message, hashlib.sha256).hexdigest()


def verify_audit_checksum(
    *,
    expected_checksum: str,
    prev_checksum: str,
    tenant_id: str,
    binding_id: str,
    version: int,
    lamport_clock: int,
    payload_hash: str,
    secret: bytes | None = None,
) -> bool:
    """Verify an HMAC-SHA256 audit chain link in constant time."""
    computed = compute_audit_checksum(
        prev_checksum=prev_checksum,
        tenant_id=tenant_id,
        binding_id=binding_id,
        version=version,
        lamport_clock=lamport_clock,
        payload_hash=payload_hash,
        secret=secret,
    )
    return hmac.compare_digest(computed, expected_checksum)


def compute_delta_checksum(
    *,
    tenant_id: str,
    binding_id: str,
    lamport_clock: int,
    delta: dict[str, Any],
    secret: bytes | None = None,
) -> str:
    """Compute HMAC-SHA256 checksum for an individual delta snapshot."""
    message = _canonical_json(
        {
            "tenant_id": tenant_id,
            "binding_id": binding_id,
            "lamport_clock": lamport_clock,
            "delta": delta,
        }
    ).encode("utf-8")
    return hmac.new(secret or _get_audit_secret(), message, hashlib.sha256).hexdigest()


def enable_tenant_degraded_mode(tenant_id: str) -> None:
    """Enable deterministic cached-snapshot fallback for a single tenant only."""
    _DEGRADED_TENANTS.add(tenant_id)


def disable_tenant_degraded_mode(tenant_id: str) -> None:
    """Disable degraded fallback for a single tenant."""
    _DEGRADED_TENANTS.discard(tenant_id)


def is_tenant_degraded(tenant_id: str) -> bool:
    """Return True if the specified tenant is currently in degraded mode."""
    return tenant_id in _DEGRADED_TENANTS


def clear_degraded_tenants() -> None:
    """Clear all degraded tenant flags."""
    _DEGRADED_TENANTS.clear()


def clear_snapshot_cache() -> None:
    """Clear all per-tenant cached snapshots."""
    _TENANT_SNAPSHOT_CACHE.clear()


def _cache_snapshot(tenant_id: str, binding_id: str, response: LiveBindingResponse) -> None:
    bucket = _TENANT_SNAPSHOT_CACHE.setdefault(tenant_id, {})
    bucket[binding_id] = response.model_dump()


def _evict_snapshot(tenant_id: str, binding_id: str) -> None:
    bucket = _TENANT_SNAPSHOT_CACHE.get(tenant_id)
    if bucket is not None:
        bucket.pop(binding_id, None)


def _row_to_response(
    row: RjGammaCoreF03State,
    *,
    correlation_id: str,
    started_at: float,
    degraded_fallback_used: bool | None = None,
) -> LiveBindingResponse:
    parsed = json.loads(row.payload_json)
    latency_ms = round((time.perf_counter() - started_at) * 1000.0, 3)
    return LiveBindingResponse(
        id=row.id,
        tenant_id=row.tenant_id,
        idempotency_key=row.idempotency_key,
        status=row.status,
        version=row.version,
        lamport_clock=row.lamport_clock,
        spec=parsed.get("spec", {}),
        state=parsed.get("state", {}),
        payload_hash=row.payload_hash,
        audit_checksum=row.audit_checksum,
        degraded_fallback_used=(
            row.degraded_fallback_used
            if degraded_fallback_used is None
            else degraded_fallback_used
        ),
        latency_ms=latency_ms,
        created_at=row.created_at,
        updated_at=row.updated_at,
        correlation_id=correlation_id,
    )


async def ensure_f03_tables(engine: AsyncEngine) -> None:
    """Ensure R30-F03 SQLModel tables exist on the given async engine."""
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)


async def create_binding(
    session: AsyncSession,
    *,
    tenant_id: str,
    idempotency_key: str,
    req: LiveBindingCreateRequest,
    correlation_id: str,
) -> tuple[LiveBindingResponse, bool]:
    """Create a live SQL binding or return an idempotent replay (201 vs 200 vs 409)."""
    started = time.perf_counter()
    spec_dict = req.spec.model_dump()
    incoming_hash = compute_payload_hash({"spec": spec_dict})

    existing_stmt = select(RjGammaCoreF03State).where(
        RjGammaCoreF03State.tenant_id == tenant_id,
        RjGammaCoreF03State.idempotency_key == idempotency_key,
    )
    existing = (await session.execute(existing_stmt)).scalar_one_or_none()
    if existing is not None:
        if hmac.compare_digest(existing.payload_hash, incoming_hash):
            resp = _row_to_response(existing, correlation_id=correlation_id, started_at=started)
            _cache_snapshot(tenant_id, existing.id, resp)
            return resp, False
        raise LiveBindingError(
            status_code=409,
            code="R30_IDEMPOTENCY_CONFLICT",
            message="Idempotency-Key was already used with a different request payload.",
            correlation_id=correlation_id,
        )

    binding_id = f"f03_{uuid.uuid4().hex[:16]}"
    now_iso = _utc_now_iso()
    audit_checksum = compute_audit_checksum(
        prev_checksum="GENESIS",
        tenant_id=tenant_id,
        binding_id=binding_id,
        version=1,
        lamport_clock=1,
        payload_hash=incoming_hash,
    )
    payload_envelope = {
        "spec": spec_dict,
        "state": {},
        "lamport_fields": {},
        "audit_chain": [
            {
                "version": 1,
                "lamport_clock": 1,
                "prev_checksum": "GENESIS",
                "checksum": audit_checksum,
            }
        ],
    }

    row = RjGammaCoreF03State(
        id=binding_id,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        status="active",
        version=1,
        lamport_clock=1,
        payload_json=_canonical_json(payload_envelope),
        payload_hash=incoming_hash,
        audit_checksum=audit_checksum,
        degraded_fallback_used=False,
        created_at=now_iso,
        updated_at=now_iso,
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        existing = (await session.execute(existing_stmt)).scalar_one_or_none()
        if existing is not None and hmac.compare_digest(existing.payload_hash, incoming_hash):
            resp = _row_to_response(existing, correlation_id=correlation_id, started_at=started)
            return resp, False
        raise LiveBindingError(
            status_code=409,
            code="R30_IDEMPOTENCY_CONFLICT",
            message="Concurrent idempotency conflict detected.",
            correlation_id=correlation_id,
        ) from exc

    await session.refresh(row)
    resp = _row_to_response(row, correlation_id=correlation_id, started_at=started)
    _cache_snapshot(tenant_id, row.id, resp)
    return resp, True


async def list_bindings(
    session: AsyncSession,
    *,
    tenant_id: str,
    correlation_id: str,
) -> tuple[list[LiveBindingResponse], bool, float]:
    """List tenant-scoped bindings, using per-tenant cached snapshot fallback when degraded."""
    started = time.perf_counter()
    if is_tenant_degraded(tenant_id):
        cached_map = _TENANT_SNAPSHOT_CACHE.get(tenant_id, {})
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        items = [
            LiveBindingResponse(
                **{
                    **snap,
                    "status": "degraded",
                    "degraded_fallback_used": True,
                    "latency_ms": latency_ms,
                    "correlation_id": correlation_id,
                }
            )
            for _, snap in sorted(cached_map.items(), key=lambda kv: kv[0])
        ]
        return items, True, latency_ms

    stmt = (
        select(RjGammaCoreF03State)
        .where(RjGammaCoreF03State.tenant_id == tenant_id)
        .order_by(RjGammaCoreF03State.created_at.asc(), RjGammaCoreF03State.id.asc())
    )
    rows = list((await session.execute(stmt)).scalars().all())
    items = []
    for row in rows:
        resp = _row_to_response(
            row,
            correlation_id=correlation_id,
            started_at=started,
            degraded_fallback_used=False,
        )
        _cache_snapshot(tenant_id, row.id, resp)
        items.append(resp)
    latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
    return items, False, latency_ms


async def _load_owned_row(
    session: AsyncSession,
    *,
    tenant_id: str,
    binding_id: str,
    correlation_id: str,
) -> RjGammaCoreF03State:
    stmt = select(RjGammaCoreF03State).where(RjGammaCoreF03State.id == binding_id)
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise LiveBindingError(
            status_code=404,
            code="R30_BINDING_NOT_FOUND",
            message=f"Binding '{binding_id}' was not found.",
            correlation_id=correlation_id,
        )
    if row.tenant_id != tenant_id:
        raise LiveBindingError(
            status_code=403,
            code="TENANT_MISMATCH",
            message="Access denied: binding belongs to another tenant.",
            correlation_id=correlation_id,
        )
    return row


async def get_binding(
    session: AsyncSession,
    *,
    tenant_id: str,
    binding_id: str,
    correlation_id: str,
) -> LiveBindingResponse:
    """Fetch a single binding with strict tenant check and per-tenant degraded fallback."""
    started = time.perf_counter()
    if is_tenant_degraded(tenant_id):
        cached = _TENANT_SNAPSHOT_CACHE.get(tenant_id, {}).get(binding_id)
        if cached is not None:
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return LiveBindingResponse(
                **{
                    **cached,
                    "status": "degraded",
                    "degraded_fallback_used": True,
                    "latency_ms": latency_ms,
                    "correlation_id": correlation_id,
                }
            )

    row = await _load_owned_row(
        session,
        tenant_id=tenant_id,
        binding_id=binding_id,
        correlation_id=correlation_id,
    )
    degraded = is_tenant_degraded(tenant_id)
    resp = _row_to_response(
        row,
        correlation_id=correlation_id,
        started_at=started,
        degraded_fallback_used=degraded,
    )
    if degraded:
        resp = resp.model_copy(update={"status": "degraded", "degraded_fallback_used": True})
    _cache_snapshot(tenant_id, row.id, resp)
    return resp


async def apply_delta(
    session: AsyncSession,
    *,
    tenant_id: str,
    binding_id: str,
    patch: DeltaPatchRequest,
    correlation_id: str,
) -> LiveBindingResponse:
    """Apply an optimistically locked, Lamport-ordered delta to a binding."""
    started = time.perf_counter()
    row = await _load_owned_row(
        session,
        tenant_id=tenant_id,
        binding_id=binding_id,
        correlation_id=correlation_id,
    )

    if patch.expected_version != row.version:
        raise LiveBindingError(
            status_code=409,
            code="R30_VERSION_CONFLICT",
            message=(
                f"Optimistic lock failed: expected_version={patch.expected_version} "
                f"does not match current version={row.version}."
            ),
            correlation_id=correlation_id,
            retryable=True,
        )

    envelope = json.loads(row.payload_json)
    state: dict[str, Any] = dict(envelope.get("state", {}))
    lamport_fields: dict[str, int] = dict(envelope.get("lamport_fields", {}))
    audit_chain: list[dict[str, Any]] = list(envelope.get("audit_chain", []))

    # Conflict-free per-field LWW reconciliation using Lamport clocks.
    for key, value in sorted(patch.delta.items()):
        existing_clock = int(lamport_fields.get(key, 0))
        if patch.lamport_clock >= existing_clock:
            state[key] = value
            lamport_fields[key] = patch.lamport_clock

    next_version = row.version + 1
    next_lamport = max(row.lamport_clock, patch.lamport_clock) + 1
    delta_checksum = compute_delta_checksum(
        tenant_id=tenant_id,
        binding_id=binding_id,
        lamport_clock=patch.lamport_clock,
        delta=patch.delta,
    )

    delta_row = RjGammaCoreF03Delta(
        id=f"f03d_{uuid.uuid4().hex[:16]}",
        binding_id=binding_id,
        tenant_id=tenant_id,
        lamport_clock=patch.lamport_clock,
        delta_json=_canonical_json(patch.delta),
        checksum=delta_checksum,
    )
    session.add(delta_row)

    new_state_hash = compute_payload_hash({"spec": envelope.get("spec", {}), "state": state})
    new_audit_checksum = compute_audit_checksum(
        prev_checksum=row.audit_checksum,
        tenant_id=tenant_id,
        binding_id=binding_id,
        version=next_version,
        lamport_clock=next_lamport,
        payload_hash=new_state_hash,
    )
    audit_chain.append(
        {
            "version": next_version,
            "lamport_clock": next_lamport,
            "prev_checksum": row.audit_checksum,
            "checksum": new_audit_checksum,
        }
    )

    envelope["state"] = state
    envelope["lamport_fields"] = lamport_fields
    envelope["audit_chain"] = audit_chain

    row.version = next_version
    row.lamport_clock = next_lamport
    row.payload_json = _canonical_json(envelope)
    row.payload_hash = new_state_hash
    row.audit_checksum = new_audit_checksum
    row.updated_at = _utc_now_iso()

    session.add(row)
    await session.commit()
    await session.refresh(row)

    resp = _row_to_response(row, correlation_id=correlation_id, started_at=started)
    _cache_snapshot(tenant_id, row.id, resp)
    return resp


async def compact_binding(
    session: AsyncSession,
    *,
    tenant_id: str,
    binding_id: str,
    correlation_id: str,
) -> tuple[LiveBindingResponse, int]:
    """Deterministically replay delta log by Lamport clock and compact into state snapshot."""
    started = time.perf_counter()
    row = await _load_owned_row(
        session,
        tenant_id=tenant_id,
        binding_id=binding_id,
        correlation_id=correlation_id,
    )

    deltas_stmt = (
        select(RjGammaCoreF03Delta)
        .where(
            RjGammaCoreF03Delta.binding_id == binding_id,
            RjGammaCoreF03Delta.tenant_id == tenant_id,
        )
        .order_by(RjGammaCoreF03Delta.lamport_clock.asc(), RjGammaCoreF03Delta.id.asc())
    )
    deltas = list((await session.execute(deltas_stmt)).scalars().all())

    envelope = json.loads(row.payload_json)
    compacted_state: dict[str, Any] = dict(envelope.get("state", {}))
    lamport_fields: dict[str, int] = dict(envelope.get("lamport_fields", {}))
    audit_chain: list[dict[str, Any]] = list(envelope.get("audit_chain", []))

    for delta_row in deltas:
        delta_payload = json.loads(delta_row.delta_json)
        for key, value in sorted(delta_payload.items()):
            existing_clock = int(lamport_fields.get(key, 0))
            if delta_row.lamport_clock >= existing_clock:
                compacted_state[key] = value
                lamport_fields[key] = delta_row.lamport_clock

    compacted_count = len(deltas)
    if compacted_count > 0:
        await session.execute(
            delete(RjGammaCoreF03Delta).where(
                RjGammaCoreF03Delta.binding_id == binding_id,
                RjGammaCoreF03Delta.tenant_id == tenant_id,
            )
        )

    next_version = row.version + 1
    next_lamport = row.lamport_clock + 1
    new_payload_hash = compute_payload_hash(
        {"spec": envelope.get("spec", {}), "state": compacted_state}
    )
    new_audit_checksum = compute_audit_checksum(
        prev_checksum=row.audit_checksum,
        tenant_id=tenant_id,
        binding_id=binding_id,
        version=next_version,
        lamport_clock=next_lamport,
        payload_hash=new_payload_hash,
    )
    audit_chain.append(
        {
            "version": next_version,
            "lamport_clock": next_lamport,
            "prev_checksum": row.audit_checksum,
            "checksum": new_audit_checksum,
            "compacted_deltas": compacted_count,
        }
    )

    envelope["state"] = compacted_state
    envelope["lamport_fields"] = lamport_fields
    envelope["audit_chain"] = audit_chain

    row.version = next_version
    row.lamport_clock = next_lamport
    row.payload_json = _canonical_json(envelope)
    row.payload_hash = new_payload_hash
    row.audit_checksum = new_audit_checksum
    row.updated_at = _utc_now_iso()

    session.add(row)
    await session.commit()
    await session.refresh(row)

    resp = _row_to_response(row, correlation_id=correlation_id, started_at=started)
    _cache_snapshot(tenant_id, row.id, resp)
    return resp, compacted_count


async def delete_binding(
    session: AsyncSession,
    *,
    tenant_id: str,
    binding_id: str,
    correlation_id: str,
) -> dict[str, Any]:
    """Cascade-delete delta snapshots, state row, and cached snapshot so nothing resurrects."""
    started = time.perf_counter()
    row = await _load_owned_row(
        session,
        tenant_id=tenant_id,
        binding_id=binding_id,
        correlation_id=correlation_id,
    )

    delta_delete_result = await session.execute(
        delete(RjGammaCoreF03Delta).where(
            RjGammaCoreF03Delta.binding_id == binding_id,
            RjGammaCoreF03Delta.tenant_id == tenant_id,
        )
    )
    deltas_purged = int(delta_delete_result.rowcount or 0)

    await session.delete(row)
    await session.commit()
    _evict_snapshot(tenant_id, binding_id)

    latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
    return {
        "deleted": True,
        "binding_id": binding_id,
        "tenant_id": tenant_id,
        "deltas_purged": deltas_purged,
        "latency_ms": latency_ms,
        "correlation_id": correlation_id,
    }
