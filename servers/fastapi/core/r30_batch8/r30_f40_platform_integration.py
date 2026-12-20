"""Layer 2 production domain engine for R30-F40 (Final Platform Integration — P5 Atelier Creative Studio)."""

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

from models.sql.r30_f40_platform_integration import (
    RjGammaPlatformHandoffEventF40,
    RjGammaPlatformIntegrationF40,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.platform.sdk.p1_p8.v1"
EVENT_TYPE = "com.atelier.r30.final_platform_integration_p5_atelier.v1"
PARTICIPATING_REPOS = {"R02", "R05", "R09", "R12", "R17", "R23", "R30", "R31", "R36"}


class F40DomainError(Exception):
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
        raise F40DomainError(500, "R30_F40_SECRET_UNCONFIGURED", "RJ_GAMMA_SIGNING_SECRET is required in production.")
    return b"rj-gamma-dev-nonprod-f40-key-32b"


def compute_hmac_checksum(tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(expected: str, tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
    return hmac.compare_digest(expected, actual)


class TenantCircuitBreaker:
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


F40_CIRCUIT_BREAKER = TenantCircuitBreaker()
F40_RATE_LIMITER = TenantTokenBucketLimiter()


class PlatformIntegrationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform_id: Literal["P1", "P5", "P6"] = "P5"
    participants: list[str] = Field(default_factory=lambda: ["R05", "R09", "R17", "R23", "R30", "R36"])
    standalone_mode: bool = True


class PlatformIntegrationPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["CONNECTED", "DEGRADED", "STANDALONE_ONLY", "ARCHIVED"] | None = None
    standalone_verified: bool | None = None


class PlatformHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_repo: str = Field(min_length=3, max_length=16)
    target_repo: str = Field(min_length=3, max_length=16)
    event_topic: str = Field(default=EVENT_TYPE, min_length=3, max_length=128)


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f40",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize(row: RjGammaPlatformIntegrationF40, handoffs: list[RjGammaPlatformHandoffEventF40]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": row.id,
        "integration_id": row.id,
        "tenant_id": row.tenant_id,
        "status": row.status,
        "version": row.version,
        "platform_id": row.platform_id,
        "sdk_version": row.sdk_version,
        "standalone_verified": row.standalone_verified,
        "participants": json.loads(row.participants_json),
        "handoffs": [
            {
                "id": h.id,
                "source_repo": h.source_repo,
                "target_repo": h.target_repo,
                "event_topic": h.event_topic,
                "standalone_ok": h.standalone_ok,
            }
            for h in handoffs
        ],
        "audit_checksum": row.audit_checksum,
        "degraded_fallback_used": row.degraded_fallback_used,
        "cloudevent": build_cloudevent(
            f"evt-{row.id}-v{row.version}",
            row.tenant_id,
            row.id,
            {"integration_id": row.id, "platform_id": row.platform_id, "status": row.status},
        ),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


class PlatformIntegrationService:
    async def create_integration(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: PlatformIntegrationCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F40_RATE_LIMITER.allow(tenant_id):
            raise F40DomainError(429, "R30_F40_RATE_LIMITED", "Per-tenant platform integration rate limit exceeded.")
        unknown = [p for p in req.participants if p not in PARTICIPATING_REPOS]
        if unknown:
            raise F40DomainError(400, "R30_F40_UNKNOWN_REPO", f"Unknown participating repos: {unknown}")

        existing = (
            await session.execute(
                select(RjGammaPlatformIntegrationF40).where(
                    RjGammaPlatformIntegrationF40.tenant_id == tenant_id,
                    RjGammaPlatformIntegrationF40.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            handoffs = (
                await session.execute(
                    select(RjGammaPlatformHandoffEventF40).where(
                        RjGammaPlatformHandoffEventF40.tenant_id == tenant_id,
                        RjGammaPlatformHandoffEventF40.integration_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize(existing, list(handoffs)), False

        degraded = F40_CIRCUIT_BREAKER.is_open(tenant_id)
        status = "STANDALONE_ONLY" if degraded else "CONNECTED"
        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        int_id = f"int-{uuid.uuid4().hex[:12]}"

        row = RjGammaPlatformIntegrationF40(
            id=int_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=status,
            version=1,
            platform_id=req.platform_id,
            sdk_version=SCHEMA_VERSION,
            standalone_verified=req.standalone_mode,
            participants_json=json.dumps(sorted(set(req.participants))),
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        await session.commit()
        return _serialize(row, []), True

    async def list_integrations(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaPlatformIntegrationF40).where(RjGammaPlatformIntegrationF40.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [_serialize(r, []) for r in rows]

    async def get_integration(self, session: AsyncSession, *, tenant_id: str, integration_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaPlatformIntegrationF40).where(
                    RjGammaPlatformIntegrationF40.id == integration_id,
                    RjGammaPlatformIntegrationF40.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F40DomainError(404, "R30_F40_NOT_FOUND", f"Platform integration '{integration_id}' not found.")
        handoffs = (
            await session.execute(
                select(RjGammaPlatformHandoffEventF40).where(
                    RjGammaPlatformHandoffEventF40.tenant_id == tenant_id,
                    RjGammaPlatformHandoffEventF40.integration_id == integration_id,
                )
            )
        ).scalars().all()
        return _serialize(row, list(handoffs))

    async def patch_integration(
        self, session: AsyncSession, *, tenant_id: str, integration_id: str, req: PlatformIntegrationPatchRequest
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaPlatformIntegrationF40).where(
                    RjGammaPlatformIntegrationF40.id == integration_id,
                    RjGammaPlatformIntegrationF40.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F40DomainError(404, "R30_F40_NOT_FOUND", f"Platform integration '{integration_id}' not found.")
        if row.version != req.expected_version:
            raise F40DomainError(
                409,
                "R30_F40_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
            )
        if req.status is not None:
            row.status = req.status
        if req.standalone_verified is not None:
            row.standalone_verified = req.standalone_verified
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        row.audit_checksum = compute_hmac_checksum(tenant_id, row.idempotency_key, row.status, row.payload_hash)
        session.add(row)
        await session.commit()
        return await self.get_integration(session, tenant_id=tenant_id, integration_id=integration_id)

    async def emit_handoff(
        self, session: AsyncSession, *, tenant_id: str, integration_id: str, req: PlatformHandoffRequest
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaPlatformIntegrationF40).where(
                    RjGammaPlatformIntegrationF40.id == integration_id,
                    RjGammaPlatformIntegrationF40.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F40DomainError(404, "R30_F40_NOT_FOUND", f"Platform integration '{integration_id}' not found.")
        if req.source_repo not in PARTICIPATING_REPOS or req.target_repo not in PARTICIPATING_REPOS:
            raise F40DomainError(400, "R30_F40_UNKNOWN_REPO", "Handoff source/target must be valid R-series repos.")
        now_iso = datetime.now(UTC).isoformat()
        session.add(
            RjGammaPlatformHandoffEventF40(
                id=f"hnd-{uuid.uuid4().hex[:12]}",
                integration_id=integration_id,
                tenant_id=tenant_id,
                source_repo=req.source_repo,
                target_repo=req.target_repo,
                event_topic=req.event_topic,
                standalone_ok=row.standalone_verified,
                created_at=now_iso,
            )
        )
        row.version += 1
        row.updated_at = now_iso
        session.add(row)
        await session.commit()
        return await self.get_integration(session, tenant_id=tenant_id, integration_id=integration_id)

    async def delete_integration(self, session: AsyncSession, *, tenant_id: str, integration_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaPlatformIntegrationF40).where(
                    RjGammaPlatformIntegrationF40.id == integration_id,
                    RjGammaPlatformIntegrationF40.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F40DomainError(404, "R30_F40_NOT_FOUND", f"Platform integration '{integration_id}' not found.")
        await session.execute(
            delete(RjGammaPlatformHandoffEventF40).where(
                RjGammaPlatformHandoffEventF40.tenant_id == tenant_id,
                RjGammaPlatformHandoffEventF40.integration_id == integration_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "integration_id": integration_id, "schema_version": SCHEMA_VERSION}
