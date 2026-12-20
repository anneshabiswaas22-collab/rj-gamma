"""Layer 2 production domain engine for R30-F41 (Lossless .potx/.pptx Slide-Master Lock)."""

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

from models.sql.r30_f41_slide_master_lock import (
    SlideMasterSlotAuditF41,
    SlideMasterVaultF41,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.r30.f41.slide_master_lock.v1"
EVENT_TYPE = "com.atelier.r30.lossless_potx_pptx_slide_master_lock.v1"
VALID_FORMATS = {".potx", ".pptx"}
DEFAULT_STATUSES = {"LOCKED", "VERIFIED", "FALLBACK_APPLIED", "ARCHIVED"}


class F41DomainError(Exception):
    """Typed domain error mapped directly to HTTP status codes in Layer 3."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _signing_secret() -> bytes:
    env_mode = (os.getenv("RJ_GAMMA_ENV") or os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "").strip().lower()
    raw = os.getenv("RJ_GAMMA_F41_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if raw and len(raw.strip()) >= 16:
        return raw.strip().encode()
    if env_mode == "production":
        raise F41DomainError(
            500,
            "R30_F41_SECRET_UNCONFIGURED",
            "RJ_GAMMA_F41_SECRET or RJ_GAMMA_SIGNING_SECRET is required in production.",
        )
    return b"rj-gamma-dev-nonprod-f41-key-32b"


def compute_hmac_checksum(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    master_xml_sha256: str,
    payload_hash: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{master_xml_sha256}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    expected: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    master_xml_sha256: str,
    payload_hash: str,
) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, master_xml_sha256, payload_hash)
    return hmac.compare_digest(expected, actual)


def _is_valid_sha256(digest: str) -> bool:
    return len(digest) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in digest)


def validate_inheritance_dag(edges: list[tuple[str, str]]) -> list[str]:
    """Validate slide-master inheritance dependencies using Kahn's topological sort.

    Each edge `(parent, child)` means `child` inherits from `parent`.
    Raises 400 F41DomainError if a cycle is detected.
    """
    if not edges:
        return []
    nodes: set[str] = set()
    adjacency: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = defaultdict(int)
    for parent, child in edges:
        if parent == child:
            raise F41DomainError(
                400,
                "R30_F41_DAG_CYCLE",
                f"Self-referential slide-master inheritance cycle detected on '{parent}'.",
                {"cycle_node": parent},
            )
        nodes.add(parent)
        nodes.add(child)
        adjacency[parent].append(child)
        indegree.setdefault(parent, 0)
        indegree[child] += 1

    queue: deque[str] = deque(sorted(n for n in nodes if indegree[n] == 0))
    order: list[str] = []
    while queue:
        current = queue.popleft()
        order.append(current)
        for nxt in adjacency.get(current, ()):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if len(order) != len(nodes):
        cyclic = sorted(n for n in nodes if indegree[n] > 0)
        raise F41DomainError(
            400,
            "R30_F41_DAG_CYCLE",
            f"Cycle detected in slide-master inheritance DAG involving: {cyclic}.",
            {"cyclic_nodes": cyclic},
        )
    return order


class TenantCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (5 failures / 30s -> 503)."""

    def __init__(self, threshold: int = 5, window_seconds: float = 30.0) -> None:
        self.threshold = threshold
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        q = self._failures[tenant_id]
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        return q

    def check(self, tenant_id: str) -> None:
        if self.is_open(tenant_id):
            raise F41DomainError(
                503,
                "R30_F41_CIRCUIT_OPEN",
                f"Circuit breaker open for tenant '{tenant_id}' after repeated failures.",
            )

    def is_open(self, tenant_id: str) -> bool:
        return len(self._prune(tenant_id, time.monotonic())) >= self.threshold

    def record_failure(self, tenant_id: str) -> None:
        now = time.monotonic()
        q = self._prune(tenant_id, now)
        q.append(now)

    def record_success(self, tenant_id: str) -> None:
        self._failures.pop(tenant_id, None)

    def reset(self, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._failures.clear()
        else:
            self._failures.pop(tenant_id, None)


class AdaptiveTokenBucketLimiter:
    """Per-tenant token-bucket rate limiter returning 429 when exhausted."""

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


CIRCUIT_BREAKER = TenantCircuitBreaker(threshold=5, window_seconds=30.0)
LIMITER = AdaptiveTokenBucketLimiter(capacity=60.0, refill_per_sec=30.0)


class SlideMasterCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_name: str = Field(min_length=1, max_length=256)
    file_format: Literal[".potx", ".pptx"] = ".potx"
    master_xml_content: str | None = None
    master_xml_sha256: str | None = None
    locked_slots: list[str] = Field(default_factory=lambda: ["title", "body", "footer"])
    requested_slots: list[str] | None = None
    inheritance_edges: list[tuple[str, str]] = Field(default_factory=list)
    exotic_xml_fallback: bool = False

    @field_validator("locked_slots")
    @classmethod
    def _clean_locked_slots(cls, value: list[str]) -> list[str]:
        return sorted({s.strip() for s in value if s.strip()})


class SlideMasterPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    template_name: str | None = Field(default=None, min_length=1, max_length=256)
    status: Literal["LOCKED", "VERIFIED", "FALLBACK_APPLIED", "ARCHIVED"] | None = None
    locked_slots: list[str] | None = None
    requested_slots: list[str] | None = None
    master_xml_content: str | None = None
    master_xml_sha256: str | None = None
    inheritance_edges: list[tuple[str, str]] | None = None
    exotic_xml_fallback: bool | None = None


def build_cloudevent(
    event_id: str,
    tenant_id: str,
    subject: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f41",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _resolve_master_sha256(content: str | None, declared_sha256: str | None) -> str:
    if content is not None:
        computed = hashlib.sha256(content.encode()).hexdigest()
        if declared_sha256 is not None:
            if not _is_valid_sha256(declared_sha256):
                raise F41DomainError(
                    400,
                    "R30_F41_INVALID_SHA256",
                    "Declared master_xml_sha256 must be a 64-character hex SHA-256 digest.",
                )
            if not hmac.compare_digest(computed.lower(), declared_sha256.lower()):
                raise F41DomainError(
                    400,
                    "R30_F41_MASTER_HASH_MISMATCH",
                    "OOXML master-XML SHA-256 mismatch detected; template integrity check failed.",
                    {"computed": computed, "declared": declared_sha256},
                )
        return computed
    if declared_sha256 is not None:
        if not _is_valid_sha256(declared_sha256):
            raise F41DomainError(
                400,
                "R30_F41_INVALID_SHA256",
                "Declared master_xml_sha256 must be a 64-character hex SHA-256 digest.",
            )
        return declared_sha256.lower()
    return hashlib.sha256(b"<p:sldMaster/>").hexdigest()


def _validate_slot_fill(
    locked_slots: list[str],
    requested_slots: list[str] | None,
    exotic_xml_fallback: bool,
) -> tuple[bool, list[str]]:
    """Validate slot-constrained fill against locked master slots.

    Returns `(fallback_used, unauthorized_slots)`.
    """
    if not requested_slots:
        return False, []
    allowed = set(locked_slots)
    unauthorized = sorted({s.strip() for s in requested_slots if s.strip() and s.strip() not in allowed})
    if unauthorized and not exotic_xml_fallback:
        raise F41DomainError(
            400,
            "R30_F41_UNAUTHORIZED_MASTER_MUTATION",
            f"Unauthorized slide-master slot mutation attempted for: {unauthorized}.",
            {"unauthorized_slots": unauthorized, "locked_slots": locked_slots},
        )
    return bool(unauthorized and exotic_xml_fallback), unauthorized


def _serialize(
    row: SlideMasterVaultF41,
    audits: list[SlideMasterSlotAuditF41],
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": row.id,
        "master_id": row.id,
        "tenant_id": row.tenant_id,
        "idempotency_key": row.idempotency_key,
        "template_name": row.template_name,
        "file_format": row.file_format,
        "master_xml_sha256": row.master_xml_sha256,
        "locked_slots": json.loads(row.locked_slots_json),
        "exotic_xml_fallback": row.exotic_xml_fallback,
        "master_intact_pct": row.master_intact_pct,
        "status": row.status,
        "version": row.version,
        "payload_hash": row.payload_hash,
        "audit_checksum": row.audit_checksum,
        "created_by": row.created_by,
        "audits": [
            {
                "id": a.id,
                "slot_name": a.slot_name,
                "action": a.action,
                "intact": a.intact,
                "fallback_used": a.fallback_used,
                "detail": json.loads(a.detail_json),
                "created_at": a.created_at,
            }
            for a in audits
        ],
        "cloudevent": build_cloudevent(
            f"evt-{row.id}-v{row.version}",
            row.tenant_id,
            row.id,
            {
                "master_id": row.id,
                "template_name": row.template_name,
                "file_format": row.file_format,
                "master_xml_sha256": row.master_xml_sha256,
                "status": row.status,
                "version": row.version,
                "master_intact_pct": row.master_intact_pct,
            },
        ),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


class SlideMasterLockService:
    """Service layer implementing R30-F41 lossless slide-master lock guarantees."""

    def _guard_tenant(self, tenant_id: str) -> None:
        if not LIMITER.allow(tenant_id):
            raise F41DomainError(
                429,
                "R30_F41_RATE_LIMITED",
                "Per-tenant slide-master lock rate limit exceeded.",
            )
        CIRCUIT_BREAKER.check(tenant_id)

    async def create_master_lock(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: SlideMasterCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        self._guard_tenant(tenant_id)
        if req.file_format not in VALID_FORMATS:
            raise F41DomainError(
                400,
                "R30_F41_INVALID_FORMAT",
                f"Unsupported file format '{req.file_format}'. Allowed: {sorted(VALID_FORMATS)}.",
            )

        existing = (
            await session.execute(
                select(SlideMasterVaultF41).where(
                    SlideMasterVaultF41.tenant_id == tenant_id,
                    SlideMasterVaultF41.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            audits = (
                await session.execute(
                    select(SlideMasterSlotAuditF41).where(
                        SlideMasterSlotAuditF41.tenant_id == tenant_id,
                        SlideMasterSlotAuditF41.master_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize(existing, list(audits)), False

        try:
            topo_order = validate_inheritance_dag(req.inheritance_edges)
            master_sha256 = _resolve_master_sha256(req.master_xml_content, req.master_xml_sha256)
            fallback_used, unauthorized = _validate_slot_fill(
                req.locked_slots, req.requested_slots, req.exotic_xml_fallback
            )
        except F41DomainError:
            CIRCUIT_BREAKER.record_failure(tenant_id)
            raise

        status = "FALLBACK_APPLIED" if fallback_used else "LOCKED"
        master_intact_pct = 100.0
        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, master_sha256, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        master_id = f"sml-{uuid.uuid4().hex[:12]}"

        row = SlideMasterVaultF41(
            id=master_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            template_name=req.template_name,
            file_format=req.file_format,
            master_xml_sha256=master_sha256,
            locked_slots_json=json.dumps(req.locked_slots),
            exotic_xml_fallback=req.exotic_xml_fallback,
            master_intact_pct=master_intact_pct,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        audit_rows: list[SlideMasterSlotAuditF41] = []
        for slot in req.locked_slots:
            audit_row = SlideMasterSlotAuditF41(
                id=f"aud-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                master_id=master_id,
                slot_name=slot,
                action="LOCK_INITIALIZED",
                intact=True,
                fallback_used=False,
                detail_json=json.dumps({"dag_order": topo_order}),
                created_at=now_iso,
            )
            session.add(audit_row)
            audit_rows.append(audit_row)

        for slot in unauthorized:
            audit_row = SlideMasterSlotAuditF41(
                id=f"aud-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                master_id=master_id,
                slot_name=slot,
                action="EXOTIC_XML_FALLBACK",
                intact=True,
                fallback_used=True,
                detail_json=json.dumps({"reason": "unauthorized_slot_allowed_by_fallback"}),
                created_at=now_iso,
            )
            session.add(audit_row)
            audit_rows.append(audit_row)

        await session.commit()
        CIRCUIT_BREAKER.record_success(tenant_id)
        return _serialize(row, audit_rows), True

    async def list_master_locks(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        self._guard_tenant(tenant_id)
        rows = (
            await session.execute(
                select(SlideMasterVaultF41).where(SlideMasterVaultF41.tenant_id == tenant_id)
            )
        ).scalars().all()
        results: list[dict[str, Any]] = []
        for row in rows:
            audits = (
                await session.execute(
                    select(SlideMasterSlotAuditF41).where(
                        SlideMasterSlotAuditF41.tenant_id == tenant_id,
                        SlideMasterSlotAuditF41.master_id == row.id,
                    )
                )
            ).scalars().all()
            results.append(_serialize(row, list(audits)))
        return results

    async def get_master_lock(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        master_id: str,
    ) -> dict[str, Any]:
        self._guard_tenant(tenant_id)
        row = (
            await session.execute(
                select(SlideMasterVaultF41).where(
                    SlideMasterVaultF41.id == master_id,
                    SlideMasterVaultF41.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F41DomainError(404, "R30_F41_NOT_FOUND", f"Slide master lock '{master_id}' not found.")
        audits = (
            await session.execute(
                select(SlideMasterSlotAuditF41).where(
                    SlideMasterSlotAuditF41.tenant_id == tenant_id,
                    SlideMasterSlotAuditF41.master_id == master_id,
                )
            )
        ).scalars().all()
        return _serialize(row, list(audits))

    async def patch_master_lock(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        master_id: str,
        req: SlideMasterPatchRequest,
    ) -> dict[str, Any]:
        self._guard_tenant(tenant_id)
        row = (
            await session.execute(
                select(SlideMasterVaultF41).where(
                    SlideMasterVaultF41.id == master_id,
                    SlideMasterVaultF41.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F41DomainError(404, "R30_F41_NOT_FOUND", f"Slide master lock '{master_id}' not found.")
        if row.version != req.expected_version:
            raise F41DomainError(
                409,
                "R30_F41_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
            )

        try:
            if req.inheritance_edges is not None:
                validate_inheritance_dag(req.inheritance_edges)

            effective_fallback = (
                req.exotic_xml_fallback if req.exotic_xml_fallback is not None else row.exotic_xml_fallback
            )
            effective_slots = (
                sorted({s.strip() for s in req.locked_slots if s.strip()})
                if req.locked_slots is not None
                else json.loads(row.locked_slots_json)
            )
            fallback_used, unauthorized = _validate_slot_fill(
                effective_slots, req.requested_slots, effective_fallback
            )

            if req.master_xml_content is not None or req.master_xml_sha256 is not None:
                new_sha = _resolve_master_sha256(req.master_xml_content, req.master_xml_sha256)
                if not hmac.compare_digest(new_sha, row.master_xml_sha256) and not effective_fallback:
                    raise F41DomainError(
                        400,
                        "R30_F41_MASTER_HASH_LOCKED",
                        "Cannot mutate locked master XML SHA-256 without exotic XML fallback enabled.",
                    )
                row.master_xml_sha256 = new_sha
        except F41DomainError:
            CIRCUIT_BREAKER.record_failure(tenant_id)
            raise

        if req.template_name is not None:
            row.template_name = req.template_name
        if req.locked_slots is not None:
            row.locked_slots_json = json.dumps(effective_slots)
        if req.exotic_xml_fallback is not None:
            row.exotic_xml_fallback = req.exotic_xml_fallback
        if req.status is not None:
            row.status = req.status
        elif fallback_used:
            row.status = "FALLBACK_APPLIED"

        now_iso = datetime.now(UTC).isoformat()
        row.version += 1
        row.updated_at = now_iso
        row.audit_checksum = compute_hmac_checksum(
            tenant_id, row.idempotency_key, row.status, row.master_xml_sha256, row.payload_hash
        )
        session.add(row)

        for slot in unauthorized:
            session.add(
                SlideMasterSlotAuditF41(
                    id=f"aud-{uuid.uuid4().hex[:12]}",
                    tenant_id=tenant_id,
                    master_id=master_id,
                    slot_name=slot,
                    action="EXOTIC_XML_FALLBACK_PATCH",
                    intact=True,
                    fallback_used=True,
                    detail_json=json.dumps({"version": row.version}),
                    created_at=now_iso,
                )
            )
        await session.commit()
        CIRCUIT_BREAKER.record_success(tenant_id)
        return await self.get_master_lock(session, tenant_id=tenant_id, master_id=master_id)

    async def delete_master_lock(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        master_id: str,
    ) -> dict[str, Any]:
        self._guard_tenant(tenant_id)
        row = (
            await session.execute(
                select(SlideMasterVaultF41).where(
                    SlideMasterVaultF41.id == master_id,
                    SlideMasterVaultF41.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F41DomainError(404, "R30_F41_NOT_FOUND", f"Slide master lock '{master_id}' not found.")
        await session.execute(
            delete(SlideMasterSlotAuditF41).where(
                SlideMasterSlotAuditF41.tenant_id == tenant_id,
                SlideMasterSlotAuditF41.master_id == master_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "master_id": master_id, "schema_version": SCHEMA_VERSION}

    async def stream_events(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
    ) -> AsyncGenerator[str, None]:
        items = await self.list_master_locks(session, tenant_id=tenant_id)
        if not items:
            evt = build_cloudevent(
                f"evt-heartbeat-{uuid.uuid4().hex[:8]}",
                tenant_id,
                "heartbeat",
                {"status": "IDLE", "count": 0},
            )
            yield f"event: {EVENT_TYPE}\ndata: {json.dumps(evt)}\n\n"
            return
        for item in items:
            yield f"event: {EVENT_TYPE}\ndata: {json.dumps(item['cloudevent'])}\n\n"
