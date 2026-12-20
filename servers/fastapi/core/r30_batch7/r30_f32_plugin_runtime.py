"""Layer 2 production domain engine for R30-F32 (Sandboxed Plugin & Marketplace Hook Runtime)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f32_plugin_runtime import (
    RjGammaInstalledExtensionsF32,
    RjGammaPluginExecutionLogF32,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.plugin.runtime.http.v1"
EVENT_TYPE = "com.atelier.r30.sandboxed_plugin_marketplace_hook_runtime.v1"
COLD_START_SLA_MS = 20.0

ALLOWED_CAPABILITIES: frozenset[str] = frozenset(
    {
        "deck:read",
        "deck:write",
        "theme:read",
        "export:pdf",
        "analytics:read",
    }
)

DENIED_CAPABILITIES: frozenset[str] = frozenset(
    {
        "*",
        "shell:exec",
        "fs:root",
        "net:raw",
        "sys:admin",
    }
)


class F32DomainError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _signing_secret() -> bytes:
    env_mode = (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or os.getenv("ENV") or "").strip().lower()
    raw = os.getenv("RJ_GAMMA_SIGNING_SECRET") or os.getenv("RJ_GAMMA_AUTH_SECRET")
    if raw and len(raw.strip()) >= 16:
        return raw.strip().encode("utf-8")
    if env_mode == "production":
        raise F32DomainError(
            500,
            "R30_F32_SECRET_UNCONFIGURED",
            "RJ_GAMMA_SIGNING_SECRET is required in production.",
        )
    return b"rj-gamma-dev-nonprod-f32-key-32b"


def compute_manifest_sha256(
    plugin_slug: str,
    plugin_version: str,
    hook_event: str,
    capabilities: list[str],
) -> str:
    canonical = json.dumps(
        {
            "plugin_slug": plugin_slug,
            "plugin_version": plugin_version,
            "hook_event": hook_event,
            "capabilities": sorted(capabilities),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_manifest_hmac(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    manifest_sha256: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{manifest_sha256}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_manifest_hmac(
    expected: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    manifest_sha256: str,
) -> bool:
    actual = compute_manifest_hmac(tenant_id, idempotency_key, status, manifest_sha256)
    return hmac.compare_digest(expected, actual)


def validate_capabilities(capabilities: list[str]) -> list[str]:
    """Validate requested capabilities against explicit sandbox allowlist."""
    if not capabilities:
        raise F32DomainError(
            400,
            "R30_F32_EMPTY_CAPABILITIES",
            "At least one explicit capability is required.",
        )
    normalized: list[str] = []
    seen: set[str] = set()
    for raw_cap in capabilities:
        cap = raw_cap.strip().lower()
        if not cap or "*" in cap or cap in DENIED_CAPABILITIES or cap not in ALLOWED_CAPABILITIES:
            raise F32DomainError(
                400,
                "R30_F32_FORBIDDEN_CAPABILITY",
                f"Capability '{raw_cap}' is denied by sandbox policy.",
                {"allowed_capabilities": sorted(ALLOWED_CAPABILITIES)},
            )
        if cap not in seen:
            seen.add(cap)
            normalized.append(cap)
    return sorted(normalized)


class TenantCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (default: 5 failures in 30s)."""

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
    """Per-tenant token-bucket rate limiter."""

    def __init__(self, capacity: int = 60, refill_per_sec: float = 30.0) -> None:
        self.capacity = float(capacity)
        self.refill_per_sec = refill_per_sec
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


F32_CIRCUIT_BREAKER = TenantCircuitBreaker(threshold=5, window_seconds=30.0)
F32_RATE_LIMITER = TenantTokenBucketLimiter()


class ExtensionInstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plugin_slug: str = Field(min_length=2, max_length=128)
    plugin_version: str = Field(default="1.0.0", min_length=1, max_length=64)
    hook_event: str = Field(min_length=2, max_length=128)
    capabilities: list[str] = Field(min_length=1, max_length=16)


class ExtensionPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["ACTIVE", "DISABLED", "DEGRADED", "QUARANTINED"] | None = None
    plugin_version: str | None = Field(default=None, min_length=1, max_length=64)
    hook_event: str | None = Field(default=None, min_length=2, max_length=128)
    capabilities: list[str] | None = Field(default=None, min_length=1, max_length=16)


class HookInvokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hook_event: str = Field(min_length=2, max_length=128)
    required_capability: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f32",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize_extension(
    ext: RjGammaInstalledExtensionsF32,
    logs: list[RjGammaPluginExecutionLogF32],
    cold_start_ms: float = 0.0,
) -> dict[str, Any]:
    capabilities: list[str] = json.loads(ext.capabilities_json)
    return {
        "schema_version": SCHEMA_VERSION,
        "id": ext.id,
        "extension_id": ext.id,
        "tenant_id": ext.tenant_id,
        "status": ext.status,
        "version": ext.version,
        "plugin_slug": ext.plugin_slug,
        "plugin_version": ext.plugin_version,
        "hook_event": ext.hook_event,
        "capabilities": capabilities,
        "manifest_sha256": ext.manifest_sha256,
        "audit_checksum": ext.audit_checksum,
        "degraded_fallback_used": ext.degraded_fallback_used,
        "cold_start_ms": round(cold_start_ms, 3),
        "cold_start_sla_ok": cold_start_ms < COLD_START_SLA_MS,
        "execution_logs": [
            {
                "id": log.id,
                "extension_id": log.extension_id,
                "hook_event": log.hook_event,
                "allowed": log.allowed,
                "cold_start_ms": log.cold_start_ms,
                "payload_sha256": log.payload_sha256,
                "created_at": log.created_at,
            }
            for log in logs
        ],
        "cloudevent": build_cloudevent(
            f"evt-{ext.id}-v{ext.version}",
            ext.tenant_id,
            ext.id,
            {
                "extension_id": ext.id,
                "plugin_slug": ext.plugin_slug,
                "plugin_version": ext.plugin_version,
                "hook_event": ext.hook_event,
                "status": ext.status,
            },
        ),
        "created_at": ext.created_at,
        "updated_at": ext.updated_at,
    }


class PluginRuntimeService:
    async def install_extension(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: ExtensionInstallRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F32_RATE_LIMITER.allow(tenant_id):
            raise F32DomainError(429, "R30_F32_RATE_LIMITED", "Per-tenant plugin runtime rate limit exceeded.")

        validated_caps = validate_capabilities(req.capabilities)

        existing = (
            await session.execute(
                select(RjGammaInstalledExtensionsF32).where(
                    RjGammaInstalledExtensionsF32.tenant_id == tenant_id,
                    RjGammaInstalledExtensionsF32.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            logs = (
                await session.execute(
                    select(RjGammaPluginExecutionLogF32).where(
                        RjGammaPluginExecutionLogF32.tenant_id == tenant_id,
                        RjGammaPluginExecutionLogF32.extension_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_extension(existing, list(logs)), False

        t0 = time.perf_counter()
        degraded = F32_CIRCUIT_BREAKER.is_open(tenant_id)
        status = "DEGRADED" if degraded else "ACTIVE"
        manifest_sha = compute_manifest_sha256(
            req.plugin_slug,
            req.plugin_version,
            req.hook_event,
            validated_caps,
        )
        checksum = compute_manifest_hmac(tenant_id, idempotency_key, status, manifest_sha)
        now_iso = datetime.now(UTC).isoformat()
        ext_id = f"ext-{uuid.uuid4().hex[:12]}"

        ext = RjGammaInstalledExtensionsF32(
            id=ext_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=status,
            version=1,
            plugin_slug=req.plugin_slug,
            plugin_version=req.plugin_version,
            hook_event=req.hook_event,
            capabilities_json=json.dumps(validated_caps),
            manifest_sha256=manifest_sha,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(ext)
        await session.commit()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return _serialize_extension(ext, [], elapsed_ms), True

    async def list_extensions(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaInstalledExtensionsF32).where(
                    RjGammaInstalledExtensionsF32.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        return [_serialize_extension(r, []) for r in rows]

    async def get_extension(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        extension_id: str,
    ) -> dict[str, Any]:
        ext = (
            await session.execute(
                select(RjGammaInstalledExtensionsF32).where(
                    RjGammaInstalledExtensionsF32.id == extension_id,
                    RjGammaInstalledExtensionsF32.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if ext is None:
            raise F32DomainError(404, "R30_F32_NOT_FOUND", f"Extension '{extension_id}' not found.")
        logs = (
            await session.execute(
                select(RjGammaPluginExecutionLogF32).where(
                    RjGammaPluginExecutionLogF32.tenant_id == tenant_id,
                    RjGammaPluginExecutionLogF32.extension_id == extension_id,
                )
            )
        ).scalars().all()
        return _serialize_extension(ext, list(logs))

    async def patch_extension(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        extension_id: str,
        req: ExtensionPatchRequest,
    ) -> dict[str, Any]:
        if not F32_RATE_LIMITER.allow(tenant_id):
            raise F32DomainError(429, "R30_F32_RATE_LIMITED", "Per-tenant plugin runtime rate limit exceeded.")

        ext = (
            await session.execute(
                select(RjGammaInstalledExtensionsF32).where(
                    RjGammaInstalledExtensionsF32.id == extension_id,
                    RjGammaInstalledExtensionsF32.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if ext is None:
            raise F32DomainError(404, "R30_F32_NOT_FOUND", f"Extension '{extension_id}' not found.")
        if ext.version != req.expected_version:
            raise F32DomainError(
                409,
                "R30_F32_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {ext.version}.",
            )

        caps: list[str] = json.loads(ext.capabilities_json)
        if req.capabilities is not None:
            caps = validate_capabilities(req.capabilities)
            ext.capabilities_json = json.dumps(caps)
        if req.status is not None:
            ext.status = req.status
        if req.plugin_version is not None:
            ext.plugin_version = req.plugin_version
        if req.hook_event is not None:
            ext.hook_event = req.hook_event

        ext.manifest_sha256 = compute_manifest_sha256(
            ext.plugin_slug,
            ext.plugin_version,
            ext.hook_event,
            caps,
        )
        ext.version += 1
        ext.updated_at = datetime.now(UTC).isoformat()
        ext.audit_checksum = compute_manifest_hmac(
            tenant_id,
            ext.idempotency_key,
            ext.status,
            ext.manifest_sha256,
        )
        session.add(ext)
        await session.commit()
        return await self.get_extension(session, tenant_id=tenant_id, extension_id=extension_id)

    async def invoke_hook(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        extension_id: str,
        req: HookInvokeRequest,
    ) -> dict[str, Any]:
        if not F32_RATE_LIMITER.allow(tenant_id):
            raise F32DomainError(429, "R30_F32_RATE_LIMITED", "Per-tenant plugin runtime rate limit exceeded.")

        ext = (
            await session.execute(
                select(RjGammaInstalledExtensionsF32).where(
                    RjGammaInstalledExtensionsF32.id == extension_id,
                    RjGammaInstalledExtensionsF32.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if ext is None:
            raise F32DomainError(404, "R30_F32_NOT_FOUND", f"Extension '{extension_id}' not found.")

        t0 = time.perf_counter()
        degraded = F32_CIRCUIT_BREAKER.is_open(tenant_id)
        granted_caps: list[str] = json.loads(ext.capabilities_json)
        req_cap = req.required_capability.strip().lower()
        payload_canonical = json.dumps(req.payload, sort_keys=True, separators=(",", ":"))
        payload_sha = hashlib.sha256(payload_canonical.encode("utf-8")).hexdigest()
        now_iso = datetime.now(UTC).isoformat()

        capability_allowed = (
            ext.status in {"ACTIVE", "DEGRADED"}
            and not degraded
            and "*" not in req_cap
            and req_cap in ALLOWED_CAPABILITIES
            and req_cap in granted_caps
        )

        if not capability_allowed:
            F32_CIRCUIT_BREAKER.record_failure(tenant_id)

        cold_start_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        log = RjGammaPluginExecutionLogF32(
            id=f"log-{uuid.uuid4().hex[:12]}",
            extension_id=ext.id,
            tenant_id=tenant_id,
            hook_event=req.hook_event,
            allowed=capability_allowed,
            cold_start_ms=cold_start_ms,
            payload_sha256=payload_sha,
            created_at=now_iso,
        )
        session.add(log)
        ext.degraded_fallback_used = degraded
        ext.updated_at = now_iso
        session.add(ext)
        await session.commit()

        return {
            "schema_version": SCHEMA_VERSION,
            "extension_id": ext.id,
            "tenant_id": tenant_id,
            "hook_event": req.hook_event,
            "required_capability": req_cap,
            "allowed": capability_allowed,
            "degraded_fallback_used": degraded,
            "cold_start_ms": cold_start_ms,
            "cold_start_sla_ok": cold_start_ms < COLD_START_SLA_MS,
            "payload_sha256": payload_sha,
            "execution_log_id": log.id,
            "cloudevent": build_cloudevent(
                f"evt-{log.id}",
                tenant_id,
                ext.id,
                {
                    "extension_id": ext.id,
                    "hook_event": req.hook_event,
                    "allowed": capability_allowed,
                    "payload_sha256": payload_sha,
                },
            ),
            "created_at": now_iso,
        }

    async def delete_extension(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        extension_id: str,
    ) -> dict[str, Any]:
        ext = (
            await session.execute(
                select(RjGammaInstalledExtensionsF32).where(
                    RjGammaInstalledExtensionsF32.id == extension_id,
                    RjGammaInstalledExtensionsF32.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if ext is None:
            raise F32DomainError(404, "R30_F32_NOT_FOUND", f"Extension '{extension_id}' not found.")

        await session.execute(
            delete(RjGammaPluginExecutionLogF32).where(
                RjGammaPluginExecutionLogF32.tenant_id == tenant_id,
                RjGammaPluginExecutionLogF32.extension_id == extension_id,
            )
        )
        await session.delete(ext)
        await session.commit()
        return {"deleted": True, "extension_id": extension_id, "schema_version": SCHEMA_VERSION}
