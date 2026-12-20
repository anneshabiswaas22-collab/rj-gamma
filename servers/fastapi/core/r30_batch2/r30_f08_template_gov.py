"""Layer 2 production domain logic for R30-F08 (Enterprise Template Governance R22).

Implements:
- Capability-based sandboxed isolate scheduler with deterministic lifecycle hooks
  ordered via Kahn's topological sort (rejecting cycles with HTTP 400).
- Versioned ABI lenses (`1.0`, `1.1`, `2.0`) projecting template descriptors onto
  the canonical `2.0` runtime ABI (rejecting unsupported ABIs with HTTP 422).
- Hard CPU/RAM quota and capability-scope enforcement (rejecting violations with HTTP 422).
- HMAC-SHA256 audit sealing using `get_validated_signing_secret()` (zero hardcoded secrets,
  zero FNV-1a/MD5).
- Per-tenant sliding-window circuit breaker and isolated degraded fallback mode.
- CloudEvents 1.0 structured event envelopes via `build_cloudevent`.
"""

from __future__ import annotations

import hashlib
import heapq
import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from models.sql.r30_f08_template_gov import (
    RjGammaCoreF08Policy,
    RjGammaCoreF08State,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlmodel import SQLModel

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION: Literal["internal.core.v1"] = "internal.core.v1"
EVENT_TYPE: Literal["com.atelier.r30.enterprise_template_governance_r22.v1"] = (
    "com.atelier.r30.enterprise_template_governance_r22.v1"
)
EVENT_SOURCE = "/rj_gamma/enterprise-template-governance-r22"
GENESIS_CHECKSUM = "0" * 64

# Hard isolate quota ceilings
MIN_ISOLATE_CPU_MS = 1
MAX_ISOLATE_CPU_MS = 5000
MIN_ISOLATE_MEMORY_MB = 16
MAX_ISOLATE_MEMORY_MB = 1024

# Supported ABI versions and their canonical lens metadata
CANONICAL_ABI_VERSION = "2.0"
SUPPORTED_ABI_LENSES: dict[str, dict[str, Any]] = {
    "1.0": {
        "source_abi": "1.0",
        "target_abi": CANONICAL_ABI_VERSION,
        "lens_id": "abi_lens_v1_0_to_v2_0",
        "compat_flags": ["legacy_slot_binding", "strict_sandbox_shim"],
        "hook_phase_map": {
            "init": "sandbox_init",
            "validate": "schema_validate",
            "render": "template_render",
            "seal": "output_seal",
        },
    },
    "1.1": {
        "source_abi": "1.1",
        "target_abi": CANONICAL_ABI_VERSION,
        "lens_id": "abi_lens_v1_1_to_v2_0",
        "compat_flags": ["strict_sandbox_shim"],
        "hook_phase_map": {
            "init": "sandbox_init",
            "validate": "schema_validate",
            "render": "template_render",
            "seal": "output_seal",
        },
    },
    "2.0": {
        "source_abi": "2.0",
        "target_abi": CANONICAL_ABI_VERSION,
        "lens_id": "abi_lens_v2_0_identity",
        "compat_flags": [],
        "hook_phase_map": {
            "init": "sandbox_init",
            "validate": "schema_validate",
            "render": "template_render",
            "seal": "output_seal",
        },
    },
}

ALLOWED_CAPABILITY_SCOPES: frozenset[str] = frozenset(
    {
        "template.read",
        "template.render",
        "assets.read",
        "theme.apply",
        "layout.measure",
        "telemetry.emit",
    }
)


class GovernanceStatus(str, Enum):
    DRAFT = "DRAFT"
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    RETIRED = "RETIRED"
    DEGRADED_FALLBACK = "DEGRADED_FALLBACK"


class F08DomainError(Exception):
    """Typed domain error mapped to deterministic HTTP status codes."""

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
    return get_validated_signing_secret(
        "RJ_GAMMA_F08_SEAL_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "AUTH_SECRET_KEY",
    )


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_sha256_hex(obj: Any) -> str:
    return hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def compute_policy_hash(
    *,
    tenant_id: str,
    capability_scope: str,
    max_cpu_ms: int,
    max_memory_mb: int,
) -> str:
    return compute_sha256_hex(
        {
            "tenant_id": tenant_id,
            "capability_scope": capability_scope,
            "max_cpu_ms": max_cpu_ms,
            "max_memory_mb": max_memory_mb,
        }
    )


def compute_hmac_audit_checksum(
    *,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    abi_version: str,
    payload: dict[str, Any],
) -> str:
    msg = (
        f"{previous_checksum}|{tenant_id}|{idempotency_key}|"
        f"{status}|{abi_version}|{_canonical_json(payload)}"
    ).encode()
    return hmac.new(_seal_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_audit_checksum(
    *,
    expected_checksum: str,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    abi_version: str,
    payload: dict[str, Any],
) -> bool:
    computed = compute_hmac_audit_checksum(
        previous_checksum=previous_checksum,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        status=status,
        abi_version=abi_version,
        payload=payload,
    )
    return hmac.compare_digest(computed, expected_checksum)


class IsolatePolicySpec(BaseModel):
    """Capability-scoped resource quota policy for a governed template."""

    model_config = ConfigDict(extra="forbid")

    capability_scope: str = Field(min_length=1, max_length=128)
    max_cpu_ms: int = Field(ge=1)
    max_memory_mb: int = Field(ge=1)


class LifecycleHookSpec(BaseModel):
    """Deterministic lifecycle hook executed inside a capability-based sandbox isolate."""

    model_config = ConfigDict(extra="forbid")

    hook_id: str = Field(min_length=1, max_length=64)
    phase: Literal["init", "validate", "render", "seal"]
    depends_on: list[str] = Field(default_factory=list, max_length=64)
    required_capabilities: list[str] = Field(default_factory=list, max_length=16)
    estimated_cpu_ms: int = Field(default=50, ge=1)
    estimated_memory_mb: int = Field(default=32, ge=1)


class TemplateGovernanceCreateRequest(BaseModel):
    """Create request for R30-F08 enterprise template governance."""

    model_config = ConfigDict(extra="forbid")

    template_name: str = Field(min_length=1, max_length=128)
    template_key: str = Field(min_length=1, max_length=64)
    abi_version: str = Field(default="2.0", min_length=1, max_length=32)
    target_status: Literal["DRAFT", "SCHEDULED", "ACTIVE"] = "ACTIVE"
    policies: list[IsolatePolicySpec] = Field(min_length=1, max_length=32)
    lifecycle_hooks: list[LifecycleHookSpec] = Field(min_length=1, max_length=128)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TemplateGovernanceUpdateRequest(BaseModel):
    """Optimistic-locked update request for R30-F08 governance records."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    target_status: GovernanceStatus | None = None
    abi_version: str | None = Field(default=None, min_length=1, max_length=32)
    policies: list[IsolatePolicySpec] | None = Field(default=None, min_length=1, max_length=32)
    lifecycle_hooks: list[LifecycleHookSpec] | None = Field(default=None, min_length=1, max_length=128)
    reason: str | None = Field(default=None, max_length=256)


def validate_abi_version(abi_version: str) -> dict[str, Any]:
    """Validate ABI version and return its versioned lens configuration."""
    normalized = abi_version.strip()
    lens = SUPPORTED_ABI_LENSES.get(normalized)
    if lens is None:
        raise F08DomainError(
            "R30_UNSUPPORTED_ABI_VERSION",
            f"Unsupported ABI version '{abi_version}'. Supported versions: {sorted(SUPPORTED_ABI_LENSES)}.",
            422,
            {"abi_version": abi_version, "supported_versions": sorted(SUPPORTED_ABI_LENSES)},
        )
    return lens


def validate_policies_and_quotas(
    policies: list[IsolatePolicySpec],
    hooks: list[LifecycleHookSpec],
) -> dict[str, Any]:
    """Enforce capability allowlist and hard CPU/RAM quotas (HTTP 422 on violation)."""
    seen_scopes: set[str] = set()
    policy_by_scope: dict[str, IsolatePolicySpec] = {}
    max_declared_cpu = 0
    max_declared_mem = 0

    for policy in policies:
        scope = policy.capability_scope.strip()
        if scope not in ALLOWED_CAPABILITY_SCOPES:
            raise F08DomainError(
                "R30_FORBIDDEN_CAPABILITY",
                f"Capability scope '{scope}' is not permitted in sandboxed isolates.",
                422,
                {
                    "capability_scope": scope,
                    "allowed_scopes": sorted(ALLOWED_CAPABILITY_SCOPES),
                },
            )
        if scope in seen_scopes:
            raise F08DomainError(
                "R30_DUPLICATE_CAPABILITY_POLICY",
                f"Duplicate policy declared for capability scope '{scope}'.",
                422,
                {"capability_scope": scope},
            )
        if policy.max_cpu_ms < MIN_ISOLATE_CPU_MS or policy.max_cpu_ms > MAX_ISOLATE_CPU_MS:
            raise F08DomainError(
                "R30_QUOTA_EXCEEDED",
                (
                    f"CPU quota {policy.max_cpu_ms}ms for '{scope}' exceeds hard isolate limit "
                    f"[{MIN_ISOLATE_CPU_MS}ms, {MAX_ISOLATE_CPU_MS}ms]."
                ),
                422,
                {
                    "capability_scope": scope,
                    "max_cpu_ms": policy.max_cpu_ms,
                    "hard_limit_cpu_ms": MAX_ISOLATE_CPU_MS,
                },
            )
        if policy.max_memory_mb < MIN_ISOLATE_MEMORY_MB or policy.max_memory_mb > MAX_ISOLATE_MEMORY_MB:
            raise F08DomainError(
                "R30_QUOTA_EXCEEDED",
                (
                    f"Memory quota {policy.max_memory_mb}MB for '{scope}' exceeds hard isolate limit "
                    f"[{MIN_ISOLATE_MEMORY_MB}MB, {MAX_ISOLATE_MEMORY_MB}MB]."
                ),
                422,
                {
                    "capability_scope": scope,
                    "max_memory_mb": policy.max_memory_mb,
                    "hard_limit_memory_mb": MAX_ISOLATE_MEMORY_MB,
                },
            )
        seen_scopes.add(scope)
        policy_by_scope[scope] = policy
        max_declared_cpu = max(max_declared_cpu, policy.max_cpu_ms)
        max_declared_mem = max(max_declared_mem, policy.max_memory_mb)

    total_hook_cpu_ms = 0
    peak_hook_memory_mb = 0
    for hook in hooks:
        if hook.estimated_cpu_ms > MAX_ISOLATE_CPU_MS:
            raise F08DomainError(
                "R30_QUOTA_EXCEEDED",
                f"Hook '{hook.hook_id}' estimated CPU {hook.estimated_cpu_ms}ms exceeds hard limit {MAX_ISOLATE_CPU_MS}ms.",
                422,
                {"hook_id": hook.hook_id, "estimated_cpu_ms": hook.estimated_cpu_ms},
            )
        if hook.estimated_memory_mb > MAX_ISOLATE_MEMORY_MB:
            raise F08DomainError(
                "R30_QUOTA_EXCEEDED",
                f"Hook '{hook.hook_id}' estimated RAM {hook.estimated_memory_mb}MB exceeds hard limit {MAX_ISOLATE_MEMORY_MB}MB.",
                422,
                {"hook_id": hook.hook_id, "estimated_memory_mb": hook.estimated_memory_mb},
            )

        for cap in hook.required_capabilities:
            if cap not in ALLOWED_CAPABILITY_SCOPES:
                raise F08DomainError(
                    "R30_FORBIDDEN_CAPABILITY",
                    f"Hook '{hook.hook_id}' requests forbidden capability '{cap}'.",
                    422,
                    {"hook_id": hook.hook_id, "capability_scope": cap},
                )
            if cap not in policy_by_scope:
                raise F08DomainError(
                    "R30_CAPABILITY_SCOPE_VIOLATION",
                    f"Hook '{hook.hook_id}' requires undeclared capability '{cap}'.",
                    422,
                    {"hook_id": hook.hook_id, "missing_capability": cap},
                )
            cap_policy = policy_by_scope[cap]
            if hook.estimated_cpu_ms > cap_policy.max_cpu_ms:
                raise F08DomainError(
                    "R30_QUOTA_EXCEEDED",
                    (
                        f"Hook '{hook.hook_id}' estimated CPU {hook.estimated_cpu_ms}ms exceeds "
                        f"policy quota {cap_policy.max_cpu_ms}ms for '{cap}'."
                    ),
                    422,
                    {
                        "hook_id": hook.hook_id,
                        "capability_scope": cap,
                        "estimated_cpu_ms": hook.estimated_cpu_ms,
                        "policy_max_cpu_ms": cap_policy.max_cpu_ms,
                    },
                )
            if hook.estimated_memory_mb > cap_policy.max_memory_mb:
                raise F08DomainError(
                    "R30_QUOTA_EXCEEDED",
                    (
                        f"Hook '{hook.hook_id}' estimated RAM {hook.estimated_memory_mb}MB exceeds "
                        f"policy quota {cap_policy.max_memory_mb}MB for '{cap}'."
                    ),
                    422,
                    {
                        "hook_id": hook.hook_id,
                        "capability_scope": cap,
                        "estimated_memory_mb": hook.estimated_memory_mb,
                        "policy_max_memory_mb": cap_policy.max_memory_mb,
                    },
                )

        total_hook_cpu_ms += hook.estimated_cpu_ms
        peak_hook_memory_mb = max(peak_hook_memory_mb, hook.estimated_memory_mb)

    if total_hook_cpu_ms > MAX_ISOLATE_CPU_MS:
        raise F08DomainError(
            "R30_QUOTA_EXCEEDED",
            f"Aggregate lifecycle hook CPU budget {total_hook_cpu_ms}ms exceeds hard isolate ceiling {MAX_ISOLATE_CPU_MS}ms.",
            422,
            {"total_hook_cpu_ms": total_hook_cpu_ms, "hard_limit_cpu_ms": MAX_ISOLATE_CPU_MS},
        )
    if peak_hook_memory_mb > max_declared_mem:
        raise F08DomainError(
            "R30_QUOTA_EXCEEDED",
            f"Peak hook memory {peak_hook_memory_mb}MB exceeds declared policy ceiling {max_declared_mem}MB.",
            422,
            {"peak_hook_memory_mb": peak_hook_memory_mb, "max_declared_memory_mb": max_declared_mem},
        )

    return {
        "declared_capabilities": sorted(seen_scopes),
        "total_hook_cpu_ms": total_hook_cpu_ms,
        "peak_hook_memory_mb": peak_hook_memory_mb,
        "max_declared_cpu_ms": max_declared_cpu,
        "max_declared_memory_mb": max_declared_mem,
        "hard_limit_cpu_ms": MAX_ISOLATE_CPU_MS,
        "hard_limit_memory_mb": MAX_ISOLATE_MEMORY_MB,
    }


def schedule_lifecycle_hooks_kahn(
    hooks: list[LifecycleHookSpec],
    abi_lens: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic Kahn's topological sort for sandboxed isolate lifecycle hooks.

    Uses a min-heap keyed by `(hook_id)` for deterministic tie-breaking.
    Rejects duplicate hook IDs, dangling dependencies, and cycles with HTTP 400.
    """
    hook_map: dict[str, LifecycleHookSpec] = {}
    for hook in hooks:
        if hook.hook_id in hook_map:
            raise F08DomainError(
                "R30_DUPLICATE_HOOK_ID",
                f"Duplicate lifecycle hook_id '{hook.hook_id}' detected.",
                400,
                {"hook_id": hook.hook_id},
            )
        hook_map[hook.hook_id] = hook

    in_degree: dict[str, int] = {hid: 0 for hid in hook_map}
    dependents: dict[str, list[str]] = {hid: [] for hid in hook_map}
    edge_count = 0

    for hook in hooks:
        seen_deps: set[str] = set()
        for dep in hook.depends_on:
            if dep not in hook_map:
                raise F08DomainError(
                    "R30_UNKNOWN_HOOK_DEPENDENCY",
                    f"Lifecycle hook '{hook.hook_id}' depends on unknown hook '{dep}'.",
                    400,
                    {"hook_id": hook.hook_id, "missing_dependency": dep},
                )
            if dep == hook.hook_id:
                raise F08DomainError(
                    "R30_DAG_CYCLE_DETECTED",
                    f"Self-referential cycle detected on lifecycle hook '{hook.hook_id}'.",
                    400,
                    {"cycle_nodes": [hook.hook_id]},
                )
            if dep in seen_deps:
                continue
            seen_deps.add(dep)
            dependents[dep].append(hook.hook_id)
            in_degree[hook.hook_id] += 1
            edge_count += 1

    ready_heap: list[str] = [hid for hid, deg in in_degree.items() if deg == 0]
    heapq.heapify(ready_heap)

    ordered_ids: list[str] = []
    while ready_heap:
        current = heapq.heappop(ready_heap)
        ordered_ids.append(current)
        for nxt in dependents[current]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                heapq.heappush(ready_heap, nxt)

    if len(ordered_ids) != len(hooks):
        remaining = sorted(hid for hid, deg in in_degree.items() if deg > 0)
        raise F08DomainError(
            "R30_DAG_CYCLE_DETECTED",
            "Cyclic lifecycle hook dependency graph is forbidden.",
            400,
            {"cycle_nodes": remaining},
        )

    phase_map: dict[str, str] = abi_lens["hook_phase_map"]
    execution_plan: list[dict[str, Any]] = []
    cumulative_cpu_ms = 0
    for idx, hid in enumerate(ordered_ids, start=1):
        hook = hook_map[hid]
        cumulative_cpu_ms += hook.estimated_cpu_ms
        execution_plan.append(
            {
                "order": idx,
                "hook_id": hook.hook_id,
                "source_phase": hook.phase,
                "canonical_phase": phase_map.get(hook.phase, hook.phase),
                "required_capabilities": sorted(set(hook.required_capabilities)),
                "estimated_cpu_ms": hook.estimated_cpu_ms,
                "estimated_memory_mb": hook.estimated_memory_mb,
                "cumulative_cpu_ms": cumulative_cpu_ms,
            }
        )

    return {
        "algorithm": "kahn_topological_sort",
        "execution_order": ordered_ids,
        "node_count": len(hooks),
        "edge_count": edge_count,
        "execution_plan": execution_plan,
        "abi_lens": {
            "lens_id": abi_lens["lens_id"],
            "source_abi": abi_lens["source_abi"],
            "target_abi": abi_lens["target_abi"],
            "compat_flags": list(abi_lens["compat_flags"]),
        },
    }


class EnterpriseTemplateGovService:
    """Per-tenant isolated R30-F08 governance service with SQLModel persistence."""

    def __init__(self) -> None:
        # Strict per-tenant degraded isolation & sliding-window circuit breaker
        self._degraded_tenants: set[str] = set()
        self._circuit_breaker = TenantSlidingWindowCircuitBreaker(
            failure_threshold=5,
            window_seconds=30.0,
        )

    def set_tenant_degraded(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def is_tenant_degraded(self, tenant_id: str) -> bool:
        return tenant_id in self._degraded_tenants or self._circuit_breaker.is_open(tenant_id)

    def record_isolate_failure(self, tenant_id: str) -> bool:
        return self._circuit_breaker.record_failure(tenant_id)

    def reset_tenant_resilience(self, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._degraded_tenants.clear()
        else:
            self._degraded_tenants.discard(tenant_id)
        self._circuit_breaker.reset(tenant_id)

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: TemplateGovernanceCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        req_dict = req.model_dump(mode="json")
        request_hash = compute_sha256_hex(req_dict)

        existing = (
            await session.execute(
                select(RjGammaCoreF08State).where(
                    RjGammaCoreF08State.tenant_id == tenant_id,
                    RjGammaCoreF08State.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()

        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, request_hash):
                raise F08DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with a conflicting request hash.",
                    409,
                )
            policies = await self._load_policies(session=session, tenant_id=tenant_id, template_id=existing.id)
            return (
                self._serialize(
                    existing,
                    policies=policies,
                    latency_ms=(time.perf_counter() - started) * 1000.0,
                ),
                False,
            )

        abi_lens = validate_abi_version(req.abi_version)
        quota_summary = validate_policies_and_quotas(req.policies, req.lifecycle_hooks)
        schedule = schedule_lifecycle_hooks_kahn(req.lifecycle_hooks, abi_lens)

        degraded = force_degraded or self.is_tenant_degraded(tenant_id)
        final_status = GovernanceStatus.DEGRADED_FALLBACK.value if degraded else req.target_status
        now = datetime.now(UTC).isoformat()
        template_id = f"f08_{uuid.uuid4().hex[:16]}"

        policy_rows: list[RjGammaCoreF08Policy] = []
        serialized_policies: list[dict[str, Any]] = []
        for pol in req.policies:
            scope = pol.capability_scope.strip()
            p_hash = compute_policy_hash(
                tenant_id=tenant_id,
                capability_scope=scope,
                max_cpu_ms=pol.max_cpu_ms,
                max_memory_mb=pol.max_memory_mb,
            )
            pol_row = RjGammaCoreF08Policy(
                id=f"pol_{uuid.uuid4().hex[:16]}",
                template_id=template_id,
                tenant_id=tenant_id,
                capability_scope=scope,
                max_cpu_ms=pol.max_cpu_ms,
                max_memory_mb=pol.max_memory_mb,
                policy_hash=p_hash,
                created_at=now,
            )
            policy_rows.append(pol_row)
            serialized_policies.append(self._serialize_policy(pol_row))

        payload_doc: dict[str, Any] = {
            "template_name": req.template_name,
            "template_key": req.template_key,
            "metadata": req.metadata,
            "lifecycle_hooks": [h.model_dump(mode="json") for h in req.lifecycle_hooks],
            "schedule": schedule,
            "quota_summary": quota_summary,
            "degraded_fallback_used": degraded,
            "isolate_mode": "read_only_safe_fallback" if degraded else "capability_sandboxed_isolate",
            "previous_checksum": GENESIS_CHECKSUM,
            "history": [],
        }
        checksum = compute_hmac_audit_checksum(
            previous_checksum=GENESIS_CHECKSUM,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=final_status,
            abi_version=req.abi_version.strip(),
            payload=payload_doc,
        )
        payload_doc["history"].append(
            {
                "version": 1,
                "status": final_status,
                "abi_version": req.abi_version.strip(),
                "previous_checksum": GENESIS_CHECKSUM,
                "audit_checksum": checksum,
                "timestamp": now,
                "reason": "initial_schedule",
            }
        )

        state_row = RjGammaCoreF08State(
            id=template_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status=final_status,
            version=1,
            abi_version=req.abi_version.strip(),
            payload_json=_canonical_json(payload_doc),
            audit_checksum=checksum,
            created_at=now,
            updated_at=now,
        )
        session.add(state_row)
        for pol_row in policy_rows:
            session.add(pol_row)
        await session.commit()
        await session.refresh(state_row)

        if not degraded:
            self._circuit_breaker.record_success(tenant_id)

        return (
            self._serialize(
                state_row,
                policies=serialized_policies,
                latency_ms=(time.perf_counter() - started) * 1000.0,
            ),
            True,
        )

    async def list_templates(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaCoreF08State)
                .where(RjGammaCoreF08State.tenant_id == tenant_id)
                .order_by(RjGammaCoreF08State.created_at.desc())
            )
        ).scalars().all()
        results: list[dict[str, Any]] = []
        for row in rows:
            policies = await self._load_policies(session=session, tenant_id=tenant_id, template_id=row.id)
            results.append(self._serialize(row, policies=policies, latency_ms=0.0))
        return results

    async def get_template(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        template_id: str,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = (
            await session.execute(
                select(RjGammaCoreF08State).where(
                    RjGammaCoreF08State.id == template_id,
                    RjGammaCoreF08State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F08DomainError(
                "R30_NOT_FOUND",
                f"Template governance record '{template_id}' not found.",
                404,
            )
        policies = await self._load_policies(session=session, tenant_id=tenant_id, template_id=row.id)
        return self._serialize(
            row,
            policies=policies,
            latency_ms=(time.perf_counter() - started) * 1000.0,
        )

    async def update_template(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        template_id: str,
        req: TemplateGovernanceUpdateRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = (
            await session.execute(
                select(RjGammaCoreF08State).where(
                    RjGammaCoreF08State.id == template_id,
                    RjGammaCoreF08State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F08DomainError(
                "R30_NOT_FOUND",
                f"Template governance record '{template_id}' not found.",
                404,
            )
        if row.version != req.expected_version:
            raise F08DomainError(
                "R30_VERSION_CONFLICT",
                f"Optimistic lock conflict: expected version {req.expected_version}, current is {row.version}.",
                409,
                {"expected_version": req.expected_version, "current_version": row.version},
            )

        payload_doc: dict[str, Any] = json.loads(row.payload_json)
        new_abi = (req.abi_version or row.abi_version).strip()
        abi_lens = validate_abi_version(new_abi)

        existing_policy_rows = (
            await session.execute(
                select(RjGammaCoreF08Policy).where(
                    RjGammaCoreF08Policy.template_id == row.id,
                    RjGammaCoreF08Policy.tenant_id == tenant_id,
                )
            )
        ).scalars().all()

        effective_policies: list[IsolatePolicySpec] = (
            req.policies
            if req.policies is not None
            else [
                IsolatePolicySpec(
                    capability_scope=p.capability_scope,
                    max_cpu_ms=p.max_cpu_ms,
                    max_memory_mb=p.max_memory_mb,
                )
                for p in existing_policy_rows
            ]
        )
        effective_hooks: list[LifecycleHookSpec] = (
            req.lifecycle_hooks
            if req.lifecycle_hooks is not None
            else [LifecycleHookSpec.model_validate(h) for h in payload_doc["lifecycle_hooks"]]
        )

        quota_summary = validate_policies_and_quotas(effective_policies, effective_hooks)
        schedule = schedule_lifecycle_hooks_kahn(effective_hooks, abi_lens)

        new_status = req.target_status.value if req.target_status is not None else row.status
        now = datetime.now(UTC).isoformat()
        previous_checksum = row.audit_checksum
        prior_history = list(payload_doc.get("history", []))

        seal_payload: dict[str, Any] = {
            "template_name": payload_doc["template_name"],
            "template_key": payload_doc["template_key"],
            "metadata": payload_doc.get("metadata", {}),
            "lifecycle_hooks": [h.model_dump(mode="json") for h in effective_hooks],
            "schedule": schedule,
            "quota_summary": quota_summary,
            "degraded_fallback_used": payload_doc.get("degraded_fallback_used", False),
            "isolate_mode": payload_doc.get("isolate_mode", "capability_sandboxed_isolate"),
            "previous_checksum": previous_checksum,
            "history": prior_history,
        }
        new_checksum = compute_hmac_audit_checksum(
            previous_checksum=previous_checksum,
            tenant_id=tenant_id,
            idempotency_key=row.idempotency_key,
            status=new_status,
            abi_version=new_abi,
            payload=seal_payload,
        )
        seal_payload["history"] = [
            *prior_history,
            {
                "version": row.version + 1,
                "status": new_status,
                "abi_version": new_abi,
                "previous_checksum": previous_checksum,
                "audit_checksum": new_checksum,
                "timestamp": now,
                "reason": req.reason or "governance_update",
            },
        ]

        if req.policies is not None:
            await session.execute(
                delete(RjGammaCoreF08Policy).where(
                    RjGammaCoreF08Policy.template_id == row.id,
                    RjGammaCoreF08Policy.tenant_id == tenant_id,
                )
            )
            for pol in req.policies:
                scope = pol.capability_scope.strip()
                p_hash = compute_policy_hash(
                    tenant_id=tenant_id,
                    capability_scope=scope,
                    max_cpu_ms=pol.max_cpu_ms,
                    max_memory_mb=pol.max_memory_mb,
                )
                session.add(
                    RjGammaCoreF08Policy(
                        id=f"pol_{uuid.uuid4().hex[:16]}",
                        template_id=row.id,
                        tenant_id=tenant_id,
                        capability_scope=scope,
                        max_cpu_ms=pol.max_cpu_ms,
                        max_memory_mb=pol.max_memory_mb,
                        policy_hash=p_hash,
                        created_at=now,
                    )
                )

        row.status = new_status
        row.abi_version = new_abi
        row.version += 1
        row.payload_json = _canonical_json(seal_payload)
        row.audit_checksum = new_checksum
        row.updated_at = now
        session.add(row)
        await session.commit()
        await session.refresh(row)

        policies = await self._load_policies(session=session, tenant_id=tenant_id, template_id=row.id)
        return self._serialize(
            row,
            policies=policies,
            latency_ms=(time.perf_counter() - started) * 1000.0,
        )

    async def build_stream_events(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        template_id: str,
    ) -> list[dict[str, Any]]:
        record = await self.get_template(session=session, tenant_id=tenant_id, template_id=template_id)
        history = record.get("history") or []
        events: list[dict[str, Any]] = []
        for entry in history:
            events.append(
                build_cloudevent(
                    event_type=EVENT_TYPE,
                    source=f"{EVENT_SOURCE}/{template_id}",
                    subject=template_id,
                    tenant_id=tenant_id,
                    event_id=f"{template_id}:v{entry['version']}",
                    data={
                        "schema_version": SCHEMA_VERSION,
                        "template_id": template_id,
                        "version": entry["version"],
                        "status": entry["status"],
                        "abi_version": entry["abi_version"],
                        "previous_checksum": entry["previous_checksum"],
                        "audit_checksum": entry["audit_checksum"],
                        "execution_order": record["schedule"]["execution_order"],
                        "degraded_fallback_used": record["degraded_fallback_used"],
                        "timestamp": entry["timestamp"],
                        "reason": entry.get("reason", ""),
                    },
                )
            )
        return events

    async def delete_template_cascading(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        template_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaCoreF08State).where(
                    RjGammaCoreF08State.id == template_id,
                    RjGammaCoreF08State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F08DomainError(
                "R30_NOT_FOUND",
                f"Template governance record '{template_id}' not found.",
                404,
            )

        deleted_policies_res = await session.execute(
            delete(RjGammaCoreF08Policy).where(
                RjGammaCoreF08Policy.template_id == template_id,
                RjGammaCoreF08Policy.tenant_id == tenant_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "deleted": True,
            "template_id": template_id,
            "tenant_id": tenant_id,
            "deleted_policies": int(deleted_policies_res.rowcount or 0),
        }

    async def _load_policies(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        template_id: str,
    ) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaCoreF08Policy)
                .where(
                    RjGammaCoreF08Policy.template_id == template_id,
                    RjGammaCoreF08Policy.tenant_id == tenant_id,
                )
                .order_by(RjGammaCoreF08Policy.capability_scope.asc())
            )
        ).scalars().all()
        return [self._serialize_policy(r) for r in rows]

    @staticmethod
    def _serialize_policy(row: RjGammaCoreF08Policy) -> dict[str, Any]:
        return {
            "id": row.id,
            "template_id": row.template_id,
            "tenant_id": row.tenant_id,
            "capability_scope": row.capability_scope,
            "max_cpu_ms": row.max_cpu_ms,
            "max_memory_mb": row.max_memory_mb,
            "policy_hash": row.policy_hash,
            "created_at": row.created_at,
        }

    @staticmethod
    def _serialize(
        row: RjGammaCoreF08State,
        *,
        policies: list[dict[str, Any]],
        latency_ms: float,
    ) -> dict[str, Any]:
        payload_doc = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "feature_id": "R30-F08",
            "event_type": EVENT_TYPE,
            "template_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "request_hash": row.request_hash,
            "status": row.status,
            "version": row.version,
            "abi_version": row.abi_version,
            "audit_checksum": row.audit_checksum,
            "template_name": payload_doc["template_name"],
            "template_key": payload_doc["template_key"],
            "metadata": payload_doc.get("metadata", {}),
            "lifecycle_hooks": payload_doc["lifecycle_hooks"],
            "schedule": payload_doc["schedule"],
            "quota_summary": payload_doc["quota_summary"],
            "degraded_fallback_used": payload_doc.get("degraded_fallback_used", False),
            "isolate_mode": payload_doc.get("isolate_mode", "capability_sandboxed_isolate"),
            "previous_checksum": payload_doc.get("previous_checksum", GENESIS_CHECKSUM),
            "history": payload_doc.get("history", []),
            "policies": policies,
            "server_latency_ms": round(latency_ms, 3),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }


async def ensure_f08_tables(engine: AsyncEngine) -> None:
    """Create R30-F08 SQLModel tables on the target async engine."""
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
