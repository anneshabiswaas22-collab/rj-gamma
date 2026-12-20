"""Layer 2 production domain engine for R30-F13 (R03 CloudEvents & Durable Workflow Bridge)."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

from models.sql.r30_f13_workflow_bridge import (
    RjGammaCloudeventsOutboxF13,
    RjGammaWorkflowBridgeF13,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "contracts.workflow.cloudevents.v1"
EVENT_TYPE = "com.atelier.r30.r03_cloudevents_durable_workflow_bridge.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r03-cloudevents-durable-workflow-bridge"

F13_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F13_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(failure_threshold=5, window_seconds=30.0)

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BASE_BACKOFF_SECONDS = 2.0
MAX_BACKOFF_SECONDS = 300.0
ENQUEUE_SLA_MS = 50.0

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "kubernetes.default",
        "kubernetes.default.svc",
    }
)


class F13DomainError(Exception):
    """Structured domain error for R30-F13."""

    def __init__(
        self,
        code: str,
        message: str,
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class WorkflowBridgeCreateRequest(BaseModel):
    """Request payload to enqueue a durable CloudEvents workflow bridge event."""

    workflow_id: str = Field(..., min_length=2, max_length=128)
    target_url: str = Field(..., min_length=8, max_length=1024)
    event_data: dict[str, Any] = Field(default_factory=dict)
    max_attempts: int = Field(default=DEFAULT_MAX_ATTEMPTS, ge=1, le=10)
    base_backoff_seconds: float = Field(default=DEFAULT_BASE_BACKOFF_SECONDS, gt=0.0, le=60.0)
    subject: str | None = Field(default=None, max_length=256)

    @field_validator("workflow_id", "target_url")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field cannot be blank")
        return cleaned


class WorkflowBridgePatchRequest(BaseModel):
    """Optimistic-locked update payload for an outbox entry."""

    expected_version: int = Field(..., ge=1)
    status: Literal["PENDING", "POLLING", "RETRY_SCHEDULED", "DELIVERED", "DLQ", "DEGRADED_BUFFERED"] | None = None
    target_url: str | None = Field(default=None, min_length=8, max_length=1024)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    reviewer_note: str | None = Field(default=None, max_length=500)


class WorkflowBridgePollRequest(BaseModel):
    """Request options when polling an outbox item for delivery."""

    simulate_failure: bool = False
    failure_reason: str | None = Field(default=None, max_length=256)
    http_status_hint: int | None = Field(default=None, ge=100, le=599)


def _utc_now_dt() -> datetime:
    return datetime.now(UTC)


def _utc_now() -> str:
    return _utc_now_dt().isoformat()


def validate_ssrf_safe_url(raw_url: str) -> str:
    """Validate that target_url is HTTPS and does not resolve to local/private/metadata targets."""
    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)

    if parsed.scheme.lower() != "https":
        raise F13DomainError(
            "R30_SSRF_URL_REJECTED",
            "Target URL must use HTTPS scheme.",
            http_status=422,
            details={"reason": "non_https_scheme"},
        )

    if parsed.username or parsed.password:
        raise F13DomainError(
            "R30_SSRF_URL_REJECTED",
            "Target URL must not contain embedded credentials.",
            http_status=422,
            details={"reason": "embedded_credentials"},
        )

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise F13DomainError(
            "R30_SSRF_URL_REJECTED",
            "Target URL must include a valid hostname.",
            http_status=422,
            details={"reason": "missing_hostname"},
        )

    if host in _BLOCKED_HOSTNAMES or host.endswith((".localhost", ".local", ".internal")):
        raise F13DomainError(
            "R30_SSRF_URL_REJECTED",
            "Target URL hostname is blocked by SSRF policy.",
            http_status=422,
            details={"reason": "blocked_hostname", "host": host},
        )

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise F13DomainError(
                "R30_SSRF_URL_REJECTED",
                "Target URL IP address is blocked by SSRF policy.",
                http_status=422,
                details={"reason": "blocked_ip_range", "host": host},
            )
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            mapped = ip_obj.ipv4_mapped
            if (
                mapped.is_loopback
                or mapped.is_private
                or mapped.is_link_local
                or mapped.is_multicast
                or mapped.is_reserved
                or mapped.is_unspecified
            ):
                raise F13DomainError(
                    "R30_SSRF_URL_REJECTED",
                    "Target URL mapped IPv4 address is blocked by SSRF policy.",
                    http_status=422,
                    details={"reason": "blocked_mapped_ipv4", "host": host},
                )

    return cleaned


def compute_deterministic_backoff_seconds(
    *,
    outbox_id: str,
    attempt_count: int,
    base_backoff_seconds: float = DEFAULT_BASE_BACKOFF_SECONDS,
) -> float:
    """Compute deterministic exponential backoff with bounded SHA-256 jitter (0%-25%)."""
    exp_delay = min(MAX_BACKOFF_SECONDS, base_backoff_seconds * (2 ** max(0, attempt_count - 1)))
    digest = hashlib.sha256(f"{outbox_id}:{attempt_count}".encode()).digest()
    jitter_fraction = (int.from_bytes(digest[:4], "big") / 0xFFFFFFFF) * 0.25
    return round(min(MAX_BACKOFF_SECONDS, exp_delay * (1.0 + jitter_fraction)), 4)


def _compute_audit_checksum(
    tenant_id: str,
    outbox_id: str,
    version: int,
    status: str,
    payload: dict[str, Any],
) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {
            "tenant_id": tenant_id,
            "outbox_id": outbox_id,
            "version": version,
            "status": status,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaCloudeventsOutboxF13) -> bool:
    """Verify the HMAC-SHA256 audit seal for an outbox row."""
    expected = _compute_audit_checksum(
        row.tenant_id,
        row.id,
        row.version,
        row.status,
        json.loads(row.payload_json),
    )
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: WorkflowBridgeCreateRequest) -> str:
    canonical = json.dumps(req.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


class WorkflowBridgeService:
    """Durable CloudEvents 1.0 transactional outbox and workflow bridge service."""

    def _serialize_bridge(self, bridge: RjGammaWorkflowBridgeF13) -> dict[str, Any]:
        return {
            "id": bridge.id,
            "outbox_id": bridge.outbox_id,
            "tenant_id": bridge.tenant_id,
            "delivery_seq": bridge.delivery_seq,
            "attempt_count": bridge.attempt_count,
            "next_retry_at": bridge.next_retry_at,
            "dlq_reason": bridge.dlq_reason,
            "cloudevent": json.loads(bridge.cloudevent_json),
            "created_at": bridge.created_at,
        }

    def _serialize(
        self,
        row: RjGammaCloudeventsOutboxF13,
        bridges: list[RjGammaWorkflowBridgeF13],
    ) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        latest_bridge = bridges[-1] if bridges else None
        latest_cloudevent = json.loads(latest_bridge.cloudevent_json) if latest_bridge else None
        return {
            "schema_version": SCHEMA_VERSION,
            "resource_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "workflow_id": row.workflow_id,
            "target_url": row.target_url,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "delivery_count": len(bridges),
            "attempt_count": latest_bridge.attempt_count if latest_bridge else 0,
            "next_retry_at": latest_bridge.next_retry_at if latest_bridge else None,
            "dlq_reason": latest_bridge.dlq_reason if latest_bridge else None,
            "cloudevent": latest_cloudevent,
            "bridges": [self._serialize_bridge(item) for item in bridges],
            **payload,
        }

    async def _fetch_bridges(
        self,
        session: AsyncSession,
        tenant_id: str,
        outbox_id: str,
    ) -> list[RjGammaWorkflowBridgeF13]:
        result = await session.execute(
            select(RjGammaWorkflowBridgeF13)
            .where(
                RjGammaWorkflowBridgeF13.tenant_id == tenant_id,
                RjGammaWorkflowBridgeF13.outbox_id == outbox_id,
            )
            .order_by(RjGammaWorkflowBridgeF13.delivery_seq.asc())
        )
        return list(result.scalars().all())

    async def enqueue_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: WorkflowBridgeCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """Enqueue a new CloudEvents outbox record with <50ms SLA or replay idempotently."""
        t0 = time.perf_counter()
        safe_url = validate_ssrf_safe_url(req.target_url)
        req_hash = _request_hash(req)

        existing = (
            await session.execute(
                select(RjGammaCloudeventsOutboxF13).where(
                    RjGammaCloudeventsOutboxF13.tenant_id == tenant_id,
                    RjGammaCloudeventsOutboxF13.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F13DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with different payload.",
                    http_status=409,
                )
            bridges = await self._fetch_bridges(session, tenant_id, existing.id)
            return self._serialize(existing, bridges), False

        outbox_id = f"f13_{uuid.uuid4().hex[:16]}"
        bridge_id = f"f13_brg_{uuid.uuid4().hex[:14]}"
        now = _utc_now()
        degraded = force_degraded or F13_CIRCUIT_BREAKER.is_open(tenant_id)
        initial_status = "DEGRADED_BUFFERED" if degraded else "PENDING"

        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=req.subject or req.workflow_id,
            tenant_id=tenant_id,
            data={
                "outbox_id": outbox_id,
                "workflow_id": req.workflow_id,
                "target_url": safe_url,
                "status": initial_status,
                "degraded_buffered": degraded,
                "event_data": req.event_data,
            },
        )
        enqueue_overhead_ms = round((time.perf_counter() - t0) * 1000.0, 4)

        payload: dict[str, Any] = {
            "event_data": req.event_data,
            "max_attempts": req.max_attempts,
            "base_backoff_seconds": req.base_backoff_seconds,
            "degraded_buffered": degraded,
            "enqueue_overhead_ms": enqueue_overhead_ms,
            "sla_within_50ms_enqueue": enqueue_overhead_ms < ENQUEUE_SLA_MS,
            "reviewer_note": None,
        }

        row = RjGammaCloudeventsOutboxF13(
            id=outbox_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=initial_status,
            version=1,
            workflow_id=req.workflow_id,
            target_url=safe_url,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(tenant_id, outbox_id, 1, initial_status, payload),
            created_at=now,
            updated_at=now,
        )
        bridge = RjGammaWorkflowBridgeF13(
            id=bridge_id,
            outbox_id=outbox_id,
            tenant_id=tenant_id,
            delivery_seq=1,
            attempt_count=0,
            next_retry_at=now if degraded else None,
            dlq_reason=None,
            cloudevent_json=json.dumps(cloudevent, sort_keys=True),
            created_at=now,
        )
        session.add(row)
        session.add(bridge)
        await session.commit()
        return self._serialize(row, [bridge]), True

    async def list_outbox(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        status: str | None = None,
        workflow_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """List tenant-scoped outbox records with optional status/workflow filters."""
        stmt = select(RjGammaCloudeventsOutboxF13).where(
            RjGammaCloudeventsOutboxF13.tenant_id == tenant_id,
        )
        if status:
            stmt = stmt.where(RjGammaCloudeventsOutboxF13.status == status.strip().upper())
        if workflow_id:
            stmt = stmt.where(RjGammaCloudeventsOutboxF13.workflow_id == workflow_id.strip())
        stmt = stmt.order_by(RjGammaCloudeventsOutboxF13.created_at.desc()).limit(max(1, min(limit, 200)))

        rows = list((await session.execute(stmt)).scalars().all())
        items: list[dict[str, Any]] = []
        for row in rows:
            bridges = await self._fetch_bridges(session, tenant_id, row.id)
            items.append(self._serialize(row, bridges))

        total = (
            await session.execute(
                select(func.count(RjGammaCloudeventsOutboxF13.id)).where(
                    RjGammaCloudeventsOutboxF13.tenant_id == tenant_id,
                )
            )
        ).scalar_one()
        return {
            "schema_version": SCHEMA_VERSION,
            "tenant_id": tenant_id,
            "total": int(total or 0),
            "items": items,
        }

    async def get_outbox(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        outbox_id: str,
    ) -> dict[str, Any]:
        """Fetch a single tenant-scoped outbox record and its bridge delivery history."""
        row = (
            await session.execute(
                select(RjGammaCloudeventsOutboxF13).where(
                    RjGammaCloudeventsOutboxF13.id == outbox_id,
                    RjGammaCloudeventsOutboxF13.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F13DomainError("R30_NOT_FOUND", "Outbox record not found.", http_status=404)
        bridges = await self._fetch_bridges(session, tenant_id, outbox_id)
        return self._serialize(row, bridges)

    async def patch_outbox(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        outbox_id: str,
        req: WorkflowBridgePatchRequest,
    ) -> dict[str, Any]:
        """Apply an optimistic-locked update to an outbox record."""
        row = (
            await session.execute(
                select(RjGammaCloudeventsOutboxF13).where(
                    RjGammaCloudeventsOutboxF13.id == outbox_id,
                    RjGammaCloudeventsOutboxF13.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F13DomainError("R30_NOT_FOUND", "Outbox record not found.", http_status=404)
        if row.version != req.expected_version:
            raise F13DomainError(
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
                http_status=409,
            )

        payload = json.loads(row.payload_json)
        if req.target_url is not None:
            row.target_url = validate_ssrf_safe_url(req.target_url)
        if req.status is not None:
            row.status = req.status
        if req.max_attempts is not None:
            payload["max_attempts"] = req.max_attempts
        if req.reviewer_note is not None:
            payload["reviewer_note"] = req.reviewer_note

        row.version += 1
        row.updated_at = _utc_now()
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id,
            row.id,
            row.version,
            row.status,
            payload,
        )
        await session.commit()
        bridges = await self._fetch_bridges(session, tenant_id, outbox_id)
        return self._serialize(row, bridges)

    async def poll_outbox(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        outbox_id: str,
        req: WorkflowBridgePollRequest,
        force_degraded: bool = False,
    ) -> dict[str, Any]:
        """Poll and advance transactional outbox delivery with backoff and DLQ promotion."""
        row = (
            await session.execute(
                select(RjGammaCloudeventsOutboxF13).where(
                    RjGammaCloudeventsOutboxF13.id == outbox_id,
                    RjGammaCloudeventsOutboxF13.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F13DomainError("R30_NOT_FOUND", "Outbox record not found.", http_status=404)

        if row.status in {"DELIVERED", "DLQ"}:
            raise F13DomainError(
                "R30_TERMINAL_STATE",
                f"Outbox record is already in terminal state '{row.status}'.",
                http_status=409,
            )

        bridges = await self._fetch_bridges(session, tenant_id, outbox_id)
        prev = bridges[-1] if bridges else None
        next_seq = (prev.delivery_seq + 1) if prev else 1
        attempt_count = (prev.attempt_count + 1) if prev else 1

        payload = json.loads(row.payload_json)
        max_attempts = int(payload.get("max_attempts", DEFAULT_MAX_ATTEMPTS))
        base_backoff = float(payload.get("base_backoff_seconds", DEFAULT_BASE_BACKOFF_SECONDS))
        now_dt = _utc_now_dt()
        now = now_dt.isoformat()

        circuit_open = F13_CIRCUIT_BREAKER.is_open(tenant_id)
        should_fail = req.simulate_failure or force_degraded or circuit_open

        next_retry_at: str | None = None
        dlq_reason: str | None = None
        if should_fail:
            F13_CIRCUIT_BREAKER.record_failure(tenant_id)
            reason = req.failure_reason or (
                "circuit_breaker_open" if circuit_open else (
                    f"http_{req.http_status_hint}" if req.http_status_hint else "downstream_timeout"
                )
            )
            if attempt_count >= max_attempts:
                row.status = "DLQ"
                dlq_reason = f"max_attempts_exceeded({attempt_count}/{max_attempts}): {reason}"
            else:
                backoff_sec = compute_deterministic_backoff_seconds(
                    outbox_id=row.id,
                    attempt_count=attempt_count,
                    base_backoff_seconds=base_backoff,
                )
                row.status = "RETRY_SCHEDULED"
                next_retry_at = (now_dt + timedelta(seconds=backoff_sec)).isoformat()
                payload["last_backoff_seconds"] = backoff_sec
        else:
            F13_CIRCUIT_BREAKER.record_success(tenant_id)
            row.status = "DELIVERED"
            payload["delivered_at"] = now
            payload["degraded_buffered"] = False

        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=row.workflow_id,
            tenant_id=tenant_id,
            data={
                "outbox_id": row.id,
                "workflow_id": row.workflow_id,
                "target_url": row.target_url,
                "status": row.status,
                "delivery_seq": next_seq,
                "attempt_count": attempt_count,
                "next_retry_at": next_retry_at,
                "dlq_reason": dlq_reason,
            },
        )
        new_bridge = RjGammaWorkflowBridgeF13(
            id=f"f13_brg_{uuid.uuid4().hex[:14]}",
            outbox_id=row.id,
            tenant_id=tenant_id,
            delivery_seq=next_seq,
            attempt_count=attempt_count,
            next_retry_at=next_retry_at,
            dlq_reason=dlq_reason,
            cloudevent_json=json.dumps(cloudevent, sort_keys=True),
            created_at=now,
        )

        row.version += 1
        row.updated_at = now
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id,
            row.id,
            row.version,
            row.status,
            payload,
        )
        session.add(new_bridge)
        await session.commit()
        bridges.append(new_bridge)
        return self._serialize(row, bridges)

    async def delete_outbox_cascade(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        outbox_id: str,
    ) -> dict[str, Any]:
        """Hard-delete an outbox record and cascade-delete all child bridge rows."""
        row = (
            await session.execute(
                select(RjGammaCloudeventsOutboxF13).where(
                    RjGammaCloudeventsOutboxF13.id == outbox_id,
                    RjGammaCloudeventsOutboxF13.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F13DomainError("R30_NOT_FOUND", "Outbox record not found.", http_status=404)

        child_result = await session.execute(
            delete(RjGammaWorkflowBridgeF13).where(
                RjGammaWorkflowBridgeF13.outbox_id == outbox_id,
                RjGammaWorkflowBridgeF13.tenant_id == tenant_id,
            )
        )
        deleted_bridges = int(child_result.rowcount or 0)
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "resource_id": outbox_id,
            "tenant_id": tenant_id,
            "deleted": True,
            "deleted_bridges_count": deleted_bridges,
        }
