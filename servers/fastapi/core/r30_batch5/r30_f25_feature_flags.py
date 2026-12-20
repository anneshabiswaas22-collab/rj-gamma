"""Layer 2 production domain engine for R30-F25 (R16 Feature Flags & Controlled Rollout SDK)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f25_feature_flags import (
    RjGammaFeatureFlagF25,
    RjGammaFlagEvaluationF25,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "contracts.flags.rollout.v1"
EVENT_TYPE = "com.atelier.r30.r16_feature_flags_controlled_rollout_sdk.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r16-feature-flags-controlled-rollout-sdk"
EVAL_SLA_MS = 5.0
_FLAG_KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,127}$")

F25_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F25_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(failure_threshold=5, window_seconds=30.0)


class F25DomainError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class FlagCreateRequest(BaseModel):
    flag_key: str = Field(..., min_length=2, max_length=128)
    rollout_percentage: int = Field(default=10, ge=0, le=100)
    kill_switch: bool = False
    allowlist_subjects: list[str] = Field(default_factory=list, max_length=200)
    denylist_subjects: list[str] = Field(default_factory=list, max_length=200)
    salt: str = Field(default="rollout-v1", min_length=2, max_length=64)

    @field_validator("flag_key")
    @classmethod
    def _validate_flag_key(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _FLAG_KEY_RE.match(cleaned):
            raise ValueError("flag_key must be lowercase alphanumeric with '.', '-', or '_'.")
        return cleaned


class FlagPatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    status: Literal["ACTIVE", "PAUSED", "ARCHIVED", "DEGRADED_FALLBACK"] | None = None
    rollout_percentage: int | None = Field(default=None, ge=0, le=100)
    kill_switch: bool | None = None
    allowlist_subjects: list[str] | None = Field(default=None, max_length=200)
    denylist_subjects: list[str] | None = Field(default=None, max_length=200)


class FlagEvaluateRequest(BaseModel):
    subject_key: str = Field(..., min_length=1, max_length=128)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def compute_rollout_bucket(tenant_id: str, flag_key: str, salt: str, subject_key: str) -> int:
    """Deterministic SHA-256 consistent-hash bucketing into [0, 99]."""
    digest = hashlib.sha256(f"{tenant_id}|{flag_key}|{salt}|{subject_key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % 100


def evaluate_flag_rule(
    *,
    tenant_id: str,
    flag_key: str,
    rollout_percentage: int,
    kill_switch: bool,
    status: str,
    allowlist: list[str],
    denylist: list[str],
    salt: str,
    subject_key: str,
) -> tuple[bool, int, str, float]:
    t0 = time.perf_counter()
    bucket = compute_rollout_bucket(tenant_id, flag_key, salt, subject_key)
    if kill_switch or status != "ACTIVE":
        return False, bucket, "KILL_SWITCH" if kill_switch else "FLAG_INACTIVE", round((time.perf_counter() - t0) * 1000.0, 4)
    if subject_key in denylist:
        return False, bucket, "DENYLIST", round((time.perf_counter() - t0) * 1000.0, 4)
    if subject_key in allowlist:
        return True, bucket, "ALLOWLIST", round((time.perf_counter() - t0) * 1000.0, 4)
    enabled = bucket < rollout_percentage
    reason = "PERCENTAGE_ROLLOUT_MATCH" if enabled else "PERCENTAGE_ROLLOUT_MISS"
    return enabled, bucket, reason, round((time.perf_counter() - t0) * 1000.0, 4)


def _compute_audit_checksum(
    tenant_id: str, flag_id: str, version: int, rollout_percentage: int, kill_switch: bool, payload: dict[str, Any]
) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {
            "tenant_id": tenant_id,
            "flag_id": flag_id,
            "version": version,
            "rollout_percentage": rollout_percentage,
            "kill_switch": kill_switch,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaFeatureFlagF25) -> bool:
    expected = _compute_audit_checksum(
        row.tenant_id, row.id, row.version, row.rollout_percentage, row.kill_switch, json.loads(row.payload_json)
    )
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: FlagCreateRequest) -> str:
    return hashlib.sha256(json.dumps(req.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class FeatureFlagRolloutService:
    def _serialize(self, row: RjGammaFeatureFlagF25) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "flag_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "flag_key": row.flag_key,
            "rollout_percentage": row.rollout_percentage,
            "kill_switch": row.kill_switch,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            **payload,
        }

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: FlagCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        req_hash = _request_hash(req)
        existing = (
            await session.execute(
                select(RjGammaFeatureFlagF25).where(
                    RjGammaFeatureFlagF25.tenant_id == tenant_id,
                    RjGammaFeatureFlagF25.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F25DomainError("R30_IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with different payload.", 409)
            return self._serialize(existing), False

        flag_id = f"f25_{uuid.uuid4().hex[:16]}"
        now = _utc_now()
        degraded = force_degraded or F25_CIRCUIT_BREAKER.is_open(tenant_id)
        status = "DEGRADED_FALLBACK" if degraded else "ACTIVE"
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=flag_id,
            tenant_id=tenant_id,
            data={"flag_key": req.flag_key, "rollout_percentage": req.rollout_percentage, "kill_switch": req.kill_switch, "status": status},
        )
        payload = {
            "allowlist_subjects": sorted(set(req.allowlist_subjects)),
            "denylist_subjects": sorted(set(req.denylist_subjects)),
            "salt": req.salt,
            "degraded_fallback": degraded,
            "cloudevent": cloudevent,
        }
        row = RjGammaFeatureFlagF25(
            id=flag_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=status,
            version=1,
            flag_key=req.flag_key,
            rollout_percentage=req.rollout_percentage,
            kill_switch=req.kill_switch,
            is_deleted=False,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(tenant_id, flag_id, 1, req.rollout_percentage, req.kill_switch, payload),
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        await session.commit()
        return self._serialize(row), True

    async def list_flags(self, *, session: AsyncSession, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaFeatureFlagF25)
                .where(RjGammaFeatureFlagF25.tenant_id == tenant_id, RjGammaFeatureFlagF25.is_deleted.is_(False))
                .order_by(RjGammaFeatureFlagF25.created_at.desc())
            )
        ).scalars().all()
        return [self._serialize(r) for r in rows]

    async def get_flag(self, *, session: AsyncSession, tenant_id: str, flag_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaFeatureFlagF25).where(
                    RjGammaFeatureFlagF25.id == flag_id,
                    RjGammaFeatureFlagF25.tenant_id == tenant_id,
                    RjGammaFeatureFlagF25.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F25DomainError("R30_NOT_FOUND", "Feature flag not found.", 404)
        return self._serialize(row)

    async def evaluate_flag(
        self, *, session: AsyncSession, tenant_id: str, flag_id: str, req: FlagEvaluateRequest
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaFeatureFlagF25).where(
                    RjGammaFeatureFlagF25.id == flag_id,
                    RjGammaFeatureFlagF25.tenant_id == tenant_id,
                    RjGammaFeatureFlagF25.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F25DomainError("R30_NOT_FOUND", "Feature flag not found.", 404)

        payload = json.loads(row.payload_json)
        enabled, bucket, reason, eval_ms = evaluate_flag_rule(
            tenant_id=tenant_id,
            flag_key=row.flag_key,
            rollout_percentage=row.rollout_percentage,
            kill_switch=row.kill_switch,
            status=row.status,
            allowlist=payload.get("allowlist_subjects", []),
            denylist=payload.get("denylist_subjects", []),
            salt=payload.get("salt", "rollout-v1"),
            subject_key=req.subject_key,
        )
        session.add(
            RjGammaFlagEvaluationF25(
                id=f"f25_eval_{uuid.uuid4().hex[:14]}",
                flag_id=flag_id,
                tenant_id=tenant_id,
                subject_key=req.subject_key,
                bucket_value=bucket,
                enabled=enabled,
                reason=reason,
                eval_ms=eval_ms,
                created_at=_utc_now(),
            )
        )
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "flag_id": flag_id,
            "flag_key": row.flag_key,
            "tenant_id": tenant_id,
            "subject_key": req.subject_key,
            "bucket_value": bucket,
            "enabled": enabled,
            "reason": reason,
            "eval_ms": eval_ms,
            "sla_under_5ms": eval_ms < EVAL_SLA_MS,
        }

    async def patch_flag(
        self, *, session: AsyncSession, tenant_id: str, flag_id: str, req: FlagPatchRequest
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaFeatureFlagF25).where(
                    RjGammaFeatureFlagF25.id == flag_id,
                    RjGammaFeatureFlagF25.tenant_id == tenant_id,
                    RjGammaFeatureFlagF25.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F25DomainError("R30_NOT_FOUND", "Feature flag not found.", 404)
        if row.version != req.expected_version:
            raise F25DomainError("R30_VERSION_CONFLICT", f"Expected version {req.expected_version}, found {row.version}.", 409)
        payload = json.loads(row.payload_json)
        if req.status is not None:
            row.status = req.status
        if req.rollout_percentage is not None:
            row.rollout_percentage = req.rollout_percentage
        if req.kill_switch is not None:
            row.kill_switch = req.kill_switch
        if req.allowlist_subjects is not None:
            payload["allowlist_subjects"] = sorted(set(req.allowlist_subjects))
        if req.denylist_subjects is not None:
            payload["denylist_subjects"] = sorted(set(req.denylist_subjects))
        row.version += 1
        row.updated_at = _utc_now()
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id, row.id, row.version, row.rollout_percentage, row.kill_switch, payload
        )
        await session.commit()
        return self._serialize(row)

    async def delete_flag_preserving_evaluations(
        self, *, session: AsyncSession, tenant_id: str, flag_id: str
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaFeatureFlagF25).where(
                    RjGammaFeatureFlagF25.id == flag_id,
                    RjGammaFeatureFlagF25.tenant_id == tenant_id,
                    RjGammaFeatureFlagF25.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F25DomainError("R30_NOT_FOUND", "Feature flag not found.", 404)
        row.is_deleted = True
        row.status = "ARCHIVED"
        row.kill_switch = True
        row.version += 1
        row.updated_at = _utc_now()
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id, row.id, row.version, row.rollout_percentage, row.kill_switch, json.loads(row.payload_json)
        )
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "flag_id": flag_id,
            "tenant_id": tenant_id,
            "deleted": True,
            "evaluations_audit_preserved": True,
        }
