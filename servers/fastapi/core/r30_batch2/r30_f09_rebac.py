"""Layer 2 production domain logic for R30-F09 (R22 Authzed ReBAC & Tenant Isolation)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from models.sql.r30_f09_rebac import (
    RjGammaRebacTupleF09,
    RjGammaReliabilityIncidentF09,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlmodel import SQLModel

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION: Literal["contracts.auth.rebac.grpc.v1"] = "contracts.auth.rebac.grpc.v1"
EVENT_TYPE: Literal["com.atelier.r30.r22_authzed_rebac_tenant_isolation.v1"] = (
    "com.atelier.r30.r22_authzed_rebac_tenant_isolation.v1"
)
EVENT_SOURCE = "/api/v2/rj_gamma/r22-authzed-rebac-tenant-isolation"
GENESIS_CHECKSUM = "0" * 64
DEFAULT_MAX_BFS_DEPTH = 12
MAX_BFS_VISITED_NODES = 1024

_IDENT_RE = re.compile(r"^[a-zA-Z0-9_.:#-]+$")
_DEFAULT_IMPLIED_RELATIONS: dict[str, list[str]] = {
    "viewer": ["editor", "owner"],
    "editor": ["owner"],
}


class PolicyStatus(str, Enum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    ENFORCED = "ENFORCED"
    DEGRADED_FALLBACK = "DEGRADED_FALLBACK"
    REVOKED = "REVOKED"


class F09DomainError(Exception):
    """Structured domain error for R30-F09."""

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


def _seal_secret() -> bytes:
    return get_validated_signing_secret()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_hmac_audit_checksum(
    *,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload: dict[str, Any],
) -> str:
    msg = f"{previous_checksum}|{tenant_id}|{idempotency_key}|{status}|{_canonical_json(payload)}".encode()
    return hmac.new(_seal_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_audit_checksum(
    *,
    expected_checksum: str,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload: dict[str, Any],
) -> bool:
    computed = compute_hmac_audit_checksum(
        previous_checksum=previous_checksum,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        status=status,
        payload=payload,
    )
    return hmac.compare_digest(computed, expected_checksum)


class RebacTupleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    object_type: str = Field(min_length=1, max_length=64)
    object_id: str = Field(min_length=1, max_length=128)
    relation: str = Field(min_length=1, max_length=64)
    subject_id: str = Field(min_length=1, max_length=128)

    @field_validator("object_type", "object_id", "relation", "subject_id")
    @classmethod
    def _validate_ident(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or not _IDENT_RE.match(cleaned):
            raise ValueError("Identifier must contain only alphanumeric, '_', '.', ':', '#', or '-' characters.")
        return cleaned

    def key(self) -> tuple[str, str, str, str]:
        return (self.object_type, self.object_id, self.relation, self.subject_id)


class RebacPolicySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_name: str = Field(min_length=1, max_length=128)
    namespace: str = Field(default="deck", min_length=1, max_length=64)
    tuples: list[RebacTupleInput] = Field(min_length=1, max_length=512)
    implied_relations: dict[str, list[str]] = Field(
        default_factory=lambda: {k: list(v) for k, v in _DEFAULT_IMPLIED_RELATIONS.items()}
    )
    max_traversal_depth: int = Field(default=DEFAULT_MAX_BFS_DEPTH, ge=1, le=32)
    strict_tenant_boundary: bool = True

    @field_validator("namespace")
    @classmethod
    def _validate_namespace(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or not _IDENT_RE.match(cleaned):
            raise ValueError("namespace contains invalid characters.")
        return cleaned


class RebacPolicyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: RebacPolicySpec
    target_status: Literal["DRAFT", "ACTIVE", "ENFORCED"] = "ENFORCED"
    correlation_id: str | None = Field(default=None, max_length=128)


class RebacPolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    target_status: PolicyStatus | None = None
    add_tuples: list[RebacTupleInput] = Field(default_factory=list, max_length=128)
    remove_tuples: list[RebacTupleInput] = Field(default_factory=list, max_length=128)
    reason: str | None = Field(default=None, max_length=256)


class RebacCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    object_type: str = Field(min_length=1, max_length=64)
    object_id: str = Field(min_length=1, max_length=128)
    relation: str = Field(min_length=1, max_length=64)
    subject_id: str = Field(min_length=1, max_length=128)
    max_depth: int | None = Field(default=None, ge=1, le=32)

    @field_validator("object_type", "object_id", "relation", "subject_id")
    @classmethod
    def _validate_ident(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or not _IDENT_RE.match(cleaned):
            raise ValueError("Identifier contains invalid characters.")
        return cleaned


@dataclass(frozen=True)
class RebacTupleRecord:
    object_type: str
    object_id: str
    relation: str
    subject_id: str


@dataclass(frozen=True)
class RebacCheckResult:
    allowed: bool
    reason: str
    witness_path: list[str]
    visited_nodes: int
    max_depth_reached: int
    cycle_detected: bool
    depth_exceeded: bool


def _expand_implied_relations(
    relation: str,
    implied_relations: dict[str, list[str]],
) -> set[str]:
    """Return all relations that satisfy `relation` via cycle-safe BFS."""
    satisfied: set[str] = {relation}
    queue: deque[str] = deque([relation])
    while queue:
        cur = queue.popleft()
        for stronger in implied_relations.get(cur, ()):
            if stronger not in satisfied:
                satisfied.add(stronger)
                queue.append(stronger)
    return satisfied


def _parse_userset_ref(subject_id: str) -> tuple[str, str, str] | None:
    """Parse `type:id#relation` userset references."""
    if "#" not in subject_id or ":" not in subject_id:
        return None
    obj_part, rel_part = subject_id.split("#", 1)
    if ":" not in obj_part or not rel_part:
        return None
    obj_type, obj_id = obj_part.split(":", 1)
    if not obj_type or not obj_id:
        return None
    return obj_type, obj_id, rel_part


def _parse_object_ref(subject_id: str) -> tuple[str, str] | None:
    """Parse `type:id` parent object references."""
    if "#" in subject_id or ":" not in subject_id:
        return None
    obj_type, obj_id = subject_id.split(":", 1)
    if not obj_type or not obj_id:
        return None
    return obj_type, obj_id


def check_permission(
    *,
    tuples: list[RebacTupleRecord],
    tenant_id: str,
    object_type: str,
    object_id: str,
    relation: str,
    subject_id: str,
    implied_relations: dict[str, list[str]] | None = None,
    max_depth: int = DEFAULT_MAX_BFS_DEPTH,
    strict_tenant_boundary: bool = True,
) -> RebacCheckResult:
    """Cycle-safe, bounded BFS ReBAC permission check over tenant-scoped tuples."""
    if strict_tenant_boundary and subject_id.startswith("tenant:"):
        parts = subject_id.split(":", 2)
        if len(parts) >= 2 and parts[1] != tenant_id:
            return RebacCheckResult(
                allowed=False,
                reason="CROSS_TENANT_SUBJECT_DENIED",
                witness_path=[],
                visited_nodes=0,
                max_depth_reached=0,
                cycle_detected=False,
                depth_exceeded=False,
            )

    rel_map = implied_relations if implied_relations is not None else _DEFAULT_IMPLIED_RELATIONS

    # Index tuples by (object_type, object_id) for O(1) adjacency lookup.
    by_object: dict[tuple[str, str], list[RebacTupleRecord]] = {}
    for tup in tuples:
        by_object.setdefault((tup.object_type, tup.object_id), []).append(tup)

    start_state = (object_type, object_id, relation)
    start_label = f"{object_type}:{object_id}#{relation}"
    queue: deque[tuple[tuple[str, str, str], int, list[str]]] = deque([(start_state, 0, [start_label])])
    visited: set[tuple[str, str, str]] = {start_state}

    cycle_detected = False
    depth_exceeded = False
    max_depth_reached = 0

    while queue:
        (cur_type, cur_id, cur_rel), depth, path = queue.popleft()
        max_depth_reached = max(max_depth_reached, depth)

        accepted_rels = _expand_implied_relations(cur_rel, rel_map)
        obj_tuples = by_object.get((cur_type, cur_id), ())

        for tup in obj_tuples:
            if tup.relation in accepted_rels:
                if tup.subject_id == subject_id:
                    return RebacCheckResult(
                        allowed=True,
                        reason="DIRECT_OR_INDIRECT_MATCH",
                        witness_path=[*path, f"({tup.relation})->{subject_id}"],
                        visited_nodes=len(visited),
                        max_depth_reached=max_depth_reached,
                        cycle_detected=cycle_detected,
                        depth_exceeded=depth_exceeded,
                    )
                userset = _parse_userset_ref(tup.subject_id)
                if userset is not None:
                    if userset in visited:
                        cycle_detected = True
                        continue
                    if depth + 1 > max_depth:
                        depth_exceeded = True
                        continue
                    if len(visited) >= MAX_BFS_VISITED_NODES:
                        depth_exceeded = True
                        continue
                    visited.add(userset)
                    next_label = f"{userset[0]}:{userset[1]}#{userset[2]}"
                    queue.append((userset, depth + 1, [*path, next_label]))

            elif tup.relation == "parent":
                parent_ref = _parse_object_ref(tup.subject_id)
                if parent_ref is not None:
                    parent_state = (parent_ref[0], parent_ref[1], cur_rel)
                    if parent_state in visited:
                        cycle_detected = True
                        continue
                    if depth + 1 > max_depth:
                        depth_exceeded = True
                        continue
                    if len(visited) >= MAX_BFS_VISITED_NODES:
                        depth_exceeded = True
                        continue
                    visited.add(parent_state)
                    next_label = f"{parent_ref[0]}:{parent_ref[1]}#{cur_rel}"
                    queue.append((parent_state, depth + 1, [*path, next_label]))

    if depth_exceeded:
        reason = "MAX_DEPTH_EXCEEDED"
    elif cycle_detected:
        reason = "CYCLE_GUARD_TERMINATED"
    else:
        reason = "NO_MATCH"

    return RebacCheckResult(
        allowed=False,
        reason=reason,
        witness_path=[],
        visited_nodes=len(visited),
        max_depth_reached=max_depth_reached,
        cycle_detected=cycle_detected,
        depth_exceeded=depth_exceeded,
    )


class RebacIsolationProductionService:
    """Per-tenant isolated R30-F09 service with SQLModel persistence, ReBAC BFS, and outbox replay."""

    def __init__(
        self,
        *,
        rate_limit_capacity: int = 120,
        rate_limit_refill: float = 2.0,
        breaker_threshold: int = 5,
        breaker_window_seconds: float = 30.0,
    ) -> None:
        self._degraded_tenants: set[str] = set()
        self.rate_limiter = TenantTokenBucketLimiter(
            capacity=rate_limit_capacity,
            refill_per_second=rate_limit_refill,
        )
        self.circuit_breaker = TenantSlidingWindowCircuitBreaker(
            failure_threshold=breaker_threshold,
            window_seconds=breaker_window_seconds,
        )

    def set_tenant_degraded(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def is_tenant_degraded(self, tenant_id: str) -> bool:
        return tenant_id in self._degraded_tenants

    def _enforce_rate_limit(self, tenant_id: str) -> int:
        decision = self.rate_limiter.check_and_consume(tenant_id)
        if not decision.allowed:
            raise F09DomainError(
                "R30_RATE_LIMITED",
                "Per-tenant adaptive token-bucket rate limit exceeded.",
                429,
                {"retry_after_seconds": decision.retry_after_seconds},
            )
        return decision.remaining

    @staticmethod
    def _audit_payload(
        *,
        spec: dict[str, Any],
        tuple_count: int,
        degraded_fallback_used: bool,
    ) -> dict[str, Any]:
        return {
            "spec": spec,
            "tuple_count": tuple_count,
            "degraded_fallback_used": degraded_fallback_used,
        }

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: RebacPolicyCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        remaining = self._enforce_rate_limit(tenant_id)

        spec_dict = req.spec.model_dump(mode="json")
        request_hash = hashlib.sha256(_canonical_json(spec_dict).encode()).hexdigest()

        existing = (
            await session.execute(
                select(RjGammaReliabilityIncidentF09).where(
                    RjGammaReliabilityIncidentF09.tenant_id == tenant_id,
                    RjGammaReliabilityIncidentF09.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()

        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, request_hash):
                raise F09DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with a conflicting request payload.",
                    409,
                )
            return (
                self._serialize(
                    existing,
                    latency_ms=(time.perf_counter() - started) * 1000.0,
                    rate_limit_remaining=remaining,
                ),
                False,
            )

        # Deduplicate input tuples deterministically while preserving order.
        seen_keys: set[tuple[str, str, str, str]] = set()
        deduped_tuples: list[RebacTupleInput] = []
        for tup in req.spec.tuples:
            k = tup.key()
            if k not in seen_keys:
                seen_keys.add(k)
                deduped_tuples.append(tup)

        breaker_open = self.circuit_breaker.is_open(tenant_id)
        degraded = force_degraded or self.is_tenant_degraded(tenant_id) or breaker_open
        final_status = PolicyStatus.DEGRADED_FALLBACK.value if degraded else req.target_status
        now = datetime.now(UTC).isoformat()
        policy_id = f"f09_{uuid.uuid4().hex[:16]}"

        audit_doc = self._audit_payload(
            spec=spec_dict,
            tuple_count=len(deduped_tuples),
            degraded_fallback_used=degraded,
        )
        checksum = compute_hmac_audit_checksum(
            previous_checksum=GENESIS_CHECKSUM,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=final_status,
            payload=audit_doc,
        )

        outbox_event = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=policy_id,
            tenant_id=tenant_id,
            data={
                "schema_version": SCHEMA_VERSION,
                "action": "policy_created",
                "policy_id": policy_id,
                "version": 1,
                "status": final_status,
                "tuple_count": len(deduped_tuples),
                "degraded_fallback_used": degraded,
                "previous_checksum": GENESIS_CHECKSUM,
                "audit_checksum": checksum,
                "correlation_id": req.correlation_id,
            },
        )
        payload_doc = {
            "spec": spec_dict,
            "tuple_count": len(deduped_tuples),
            "degraded_fallback_used": degraded,
            "outbox": [outbox_event],
        }

        parent_row = RjGammaReliabilityIncidentF09(
            id=policy_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status=final_status,
            version=1,
            payload_json=_canonical_json(payload_doc),
            audit_checksum=checksum,
            created_at=now,
            updated_at=now,
        )
        session.add(parent_row)

        for tup in deduped_tuples:
            session.add(
                RjGammaRebacTupleF09(
                    id=f"tup_{uuid.uuid4().hex[:16]}",
                    policy_id=policy_id,
                    tenant_id=tenant_id,
                    object_type=tup.object_type,
                    object_id=tup.object_id,
                    relation=tup.relation,
                    subject_id=tup.subject_id,
                    created_at=now,
                )
            )

        await session.commit()
        await session.refresh(parent_row)
        return (
            self._serialize(
                parent_row,
                latency_ms=(time.perf_counter() - started) * 1000.0,
                rate_limit_remaining=remaining,
            ),
            True,
        )

    async def list_policies(self, *, session: AsyncSession, tenant_id: str) -> list[dict[str, Any]]:
        remaining = self._enforce_rate_limit(tenant_id)
        rows = (
            await session.execute(
                select(RjGammaReliabilityIncidentF09)
                .where(RjGammaReliabilityIncidentF09.tenant_id == tenant_id)
                .order_by(RjGammaReliabilityIncidentF09.created_at.desc())
            )
        ).scalars().all()
        return [self._serialize(r, latency_ms=0.0, rate_limit_remaining=remaining) for r in rows]

    async def get_policy(self, *, session: AsyncSession, tenant_id: str, policy_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        remaining = self._enforce_rate_limit(tenant_id)
        row = (
            await session.execute(
                select(RjGammaReliabilityIncidentF09).where(
                    RjGammaReliabilityIncidentF09.id == policy_id,
                    RjGammaReliabilityIncidentF09.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F09DomainError("R30_NOT_FOUND", f"ReBAC policy '{policy_id}' not found.", 404)
        return self._serialize(
            row,
            latency_ms=(time.perf_counter() - started) * 1000.0,
            rate_limit_remaining=remaining,
        )

    async def update_policy(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
        req: RebacPolicyUpdateRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        remaining = self._enforce_rate_limit(tenant_id)
        row = (
            await session.execute(
                select(RjGammaReliabilityIncidentF09).where(
                    RjGammaReliabilityIncidentF09.id == policy_id,
                    RjGammaReliabilityIncidentF09.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F09DomainError("R30_NOT_FOUND", f"ReBAC policy '{policy_id}' not found.", 404)
        if row.version != req.expected_version:
            raise F09DomainError(
                "R30_VERSION_CONFLICT",
                f"Optimistic lock conflict: expected version {req.expected_version}, current is {row.version}.",
                409,
            )

        now = datetime.now(UTC).isoformat()

        # Apply tuple removals scoped strictly to (tenant_id, policy_id).
        for rem in req.remove_tuples:
            await session.execute(
                delete(RjGammaRebacTupleF09).where(
                    RjGammaRebacTupleF09.tenant_id == tenant_id,
                    RjGammaRebacTupleF09.policy_id == policy_id,
                    RjGammaRebacTupleF09.object_type == rem.object_type,
                    RjGammaRebacTupleF09.object_id == rem.object_id,
                    RjGammaRebacTupleF09.relation == rem.relation,
                    RjGammaRebacTupleF09.subject_id == rem.subject_id,
                )
            )

        existing_tuples = (
            await session.execute(
                select(RjGammaRebacTupleF09).where(
                    RjGammaRebacTupleF09.tenant_id == tenant_id,
                    RjGammaRebacTupleF09.policy_id == policy_id,
                )
            )
        ).scalars().all()
        existing_keys = {
            (t.object_type, t.object_id, t.relation, t.subject_id)
            for t in existing_tuples
        }

        for add_t in req.add_tuples:
            key = add_t.key()
            if key not in existing_keys:
                existing_keys.add(key)
                session.add(
                    RjGammaRebacTupleF09(
                        id=f"tup_{uuid.uuid4().hex[:16]}",
                        policy_id=policy_id,
                        tenant_id=tenant_id,
                        object_type=add_t.object_type,
                        object_id=add_t.object_id,
                        relation=add_t.relation,
                        subject_id=add_t.subject_id,
                        created_at=now,
                    )
                )

        payload_doc = json.loads(row.payload_json)
        new_status = req.target_status.value if req.target_status is not None else row.status
        spec_dict = payload_doc["spec"]
        spec_dict["tuples"] = [
            {
                "object_type": k[0],
                "object_id": k[1],
                "relation": k[2],
                "subject_id": k[3],
            }
            for k in sorted(existing_keys)
        ]
        degraded = bool(payload_doc.get("degraded_fallback_used", False)) or (
            new_status == PolicyStatus.DEGRADED_FALLBACK.value
        )
        audit_doc = self._audit_payload(
            spec=spec_dict,
            tuple_count=len(existing_keys),
            degraded_fallback_used=degraded,
        )
        new_checksum = compute_hmac_audit_checksum(
            previous_checksum=row.audit_checksum,
            tenant_id=tenant_id,
            idempotency_key=row.idempotency_key,
            status=new_status,
            payload=audit_doc,
        )

        outbox: list[dict[str, Any]] = list(payload_doc.get("outbox", []))
        outbox.append(
            build_cloudevent(
                event_type=EVENT_TYPE,
                source=EVENT_SOURCE,
                subject=policy_id,
                tenant_id=tenant_id,
                data={
                    "schema_version": SCHEMA_VERSION,
                    "action": "policy_updated",
                    "policy_id": policy_id,
                    "version": row.version + 1,
                    "status": new_status,
                    "tuple_count": len(existing_keys),
                    "degraded_fallback_used": degraded,
                    "previous_checksum": row.audit_checksum,
                    "audit_checksum": new_checksum,
                    "reason": req.reason,
                },
            )
        )
        payload_doc["spec"] = spec_dict
        payload_doc["tuple_count"] = len(existing_keys)
        payload_doc["degraded_fallback_used"] = degraded
        payload_doc["outbox"] = outbox

        row.status = new_status
        row.version += 1
        row.audit_checksum = new_checksum
        row.payload_json = _canonical_json(payload_doc)
        row.updated_at = now
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return self._serialize(
            row,
            latency_ms=(time.perf_counter() - started) * 1000.0,
            rate_limit_remaining=remaining,
        )

    async def evaluate_permission(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
        req: RebacCheckRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        remaining = self._enforce_rate_limit(tenant_id)
        row = (
            await session.execute(
                select(RjGammaReliabilityIncidentF09).where(
                    RjGammaReliabilityIncidentF09.id == policy_id,
                    RjGammaReliabilityIncidentF09.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F09DomainError("R30_NOT_FOUND", f"ReBAC policy '{policy_id}' not found.", 404)

        payload_doc = json.loads(row.payload_json)
        spec_dict = payload_doc["spec"]
        breaker_open = self.circuit_breaker.is_open(tenant_id)
        degraded = (
            self.is_tenant_degraded(tenant_id)
            or breaker_open
            or row.status in {PolicyStatus.DEGRADED_FALLBACK.value, PolicyStatus.REVOKED.value}
        )

        if degraded:
            return {
                "schema_version": SCHEMA_VERSION,
                "feature_id": "R30-F09",
                "policy_id": policy_id,
                "tenant_id": tenant_id,
                "allowed": False,
                "reason": "DEGRADED_FALLBACK_FAIL_CLOSED",
                "witness_path": [],
                "visited_nodes": 0,
                "max_depth_reached": 0,
                "cycle_detected": False,
                "depth_exceeded": False,
                "degraded_fallback_used": True,
                "circuit_breaker_open": breaker_open,
                "rate_limit_remaining": remaining,
                "server_latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            }

        tuple_rows = (
            await session.execute(
                select(RjGammaRebacTupleF09).where(
                    RjGammaRebacTupleF09.tenant_id == tenant_id,
                    RjGammaRebacTupleF09.policy_id == policy_id,
                )
            )
        ).scalars().all()
        tuples = [
            RebacTupleRecord(
                object_type=t.object_type,
                object_id=t.object_id,
                relation=t.relation,
                subject_id=t.subject_id,
            )
            for t in tuple_rows
        ]
        effective_depth = min(
            req.max_depth or int(spec_dict.get("max_traversal_depth", DEFAULT_MAX_BFS_DEPTH)),
            int(spec_dict.get("max_traversal_depth", DEFAULT_MAX_BFS_DEPTH)),
        )
        result = check_permission(
            tuples=tuples,
            tenant_id=tenant_id,
            object_type=req.object_type,
            object_id=req.object_id,
            relation=req.relation,
            subject_id=req.subject_id,
            implied_relations=spec_dict.get("implied_relations"),
            max_depth=effective_depth,
            strict_tenant_boundary=bool(spec_dict.get("strict_tenant_boundary", True)),
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "feature_id": "R30-F09",
            "policy_id": policy_id,
            "tenant_id": tenant_id,
            "allowed": result.allowed,
            "reason": result.reason,
            "witness_path": result.witness_path,
            "visited_nodes": result.visited_nodes,
            "max_depth_reached": result.max_depth_reached,
            "cycle_detected": result.cycle_detected,
            "depth_exceeded": result.depth_exceeded,
            "degraded_fallback_used": False,
            "circuit_breaker_open": False,
            "rate_limit_remaining": remaining,
            "server_latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }

    async def get_outbox_events(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
    ) -> list[dict[str, Any]]:
        row = (
            await session.execute(
                select(RjGammaReliabilityIncidentF09).where(
                    RjGammaReliabilityIncidentF09.id == policy_id,
                    RjGammaReliabilityIncidentF09.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F09DomainError("R30_NOT_FOUND", f"ReBAC policy '{policy_id}' not found.", 404)
        payload_doc = json.loads(row.payload_json)
        return list(payload_doc.get("outbox", []))

    async def delete_policy_cascading(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        policy_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaReliabilityIncidentF09).where(
                    RjGammaReliabilityIncidentF09.id == policy_id,
                    RjGammaReliabilityIncidentF09.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F09DomainError("R30_NOT_FOUND", f"ReBAC policy '{policy_id}' not found.", 404)

        del_result = await session.execute(
            delete(RjGammaRebacTupleF09).where(
                RjGammaRebacTupleF09.policy_id == policy_id,
                RjGammaRebacTupleF09.tenant_id == tenant_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {
            "deleted": True,
            "policy_id": policy_id,
            "tenant_id": tenant_id,
            "deleted_tuples": int(del_result.rowcount or 0),
        }

    @staticmethod
    def _serialize(
        row: RjGammaReliabilityIncidentF09,
        *,
        latency_ms: float,
        rate_limit_remaining: int,
    ) -> dict[str, Any]:
        payload_doc = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "feature_id": "R30-F09",
            "policy_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "request_hash": row.request_hash,
            "status": row.status,
            "version": row.version,
            "audit_checksum": row.audit_checksum,
            "tuple_count": int(payload_doc.get("tuple_count", 0)),
            "degraded_fallback_used": bool(payload_doc.get("degraded_fallback_used", False)),
            "outbox_event_count": len(payload_doc.get("outbox", [])),
            "rate_limit_remaining": rate_limit_remaining,
            "server_latency_ms": round(latency_ms, 3),
            "spec": payload_doc["spec"],
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }


async def ensure_f09_tables(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
