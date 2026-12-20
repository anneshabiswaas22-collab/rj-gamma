"""Layer 2 production domain engine for R30-F34 (Offline-First Responsive PWA & Push Alerts)."""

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

from models.sql.r30_f34_pwa_sync import (
    RjGammaMobileMutationsF34,
    RjGammaMobileSyncCursorsF34,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.pwa.sync.http.v1"
EVENT_TYPE = "com.atelier.r30.offline_first_responsive_pwa_push_alerts.v1"
MIN_LIGHTHOUSE_PWA_SCORE = 95


class F34DomainError(Exception):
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
    env_mode = (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or os.getenv("ENV") or "").strip().lower()
    raw = os.getenv("RJ_GAMMA_SIGNING_SECRET") or os.getenv("RJ_GAMMA_AUTH_SECRET")
    if raw and len(raw.strip()) >= 16:
        return raw.strip().encode("utf-8")
    if env_mode == "production":
        raise F34DomainError(
            500,
            "R30_F34_SECRET_UNCONFIGURED",
            "RJ_GAMMA_SIGNING_SECRET is required in production.",
        )
    return b"rj-gamma-dev-nonprod-f34-key-32b"


def hash_push_endpoint(raw_endpoint: str) -> str:
    """Hash a Web Push subscription endpoint using SHA-256 so raw URLs are never persisted."""
    return hashlib.sha256(raw_endpoint.strip().encode("utf-8")).hexdigest()


def compute_hmac_checksum(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload_hash: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    expected: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload_hash: str,
) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
    return hmac.compare_digest(expected, actual)


class TenantCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (default: 5 failures / 30s)."""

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


F34_CIRCUIT_BREAKER = TenantCircuitBreaker(threshold=5, window_seconds=30.0)
F34_RATE_LIMITER = TenantTokenBucketLimiter(capacity=60, refill_per_sec=30.0)


class OfflineMutationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_seq: int = Field(ge=1)
    entity_ref: str = Field(min_length=1, max_length=256)
    op_type: Literal["UPSERT", "DELETE", "PATCH", "ACK"]


class PwaSyncCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(min_length=1, max_length=128)
    push_endpoint: str = Field(min_length=8, max_length=1024)
    pwa_score: int = Field(default=98, ge=0, le=100)
    initial_cursor_seq: int = Field(default=0, ge=0)
    pending_mutations: list[OfflineMutationItem] = Field(default_factory=list, max_length=200)


class PwaSyncPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["SYNCED", "DEGRADED", "PAUSED", "ARCHIVED"] | None = None
    push_endpoint: str | None = Field(default=None, min_length=8, max_length=1024)
    pwa_score: int | None = Field(default=None, ge=0, le=100)


class PwaReplayQueueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mutations: list[OfflineMutationItem] = Field(min_length=1, max_length=200)


def _validate_push_endpoint(raw_endpoint: str) -> None:
    stripped = raw_endpoint.strip()
    if not stripped.startswith("https://"):
        raise F34DomainError(
            400,
            "R30_F34_INVALID_PUSH_ENDPOINT",
            "Push alert subscription endpoint must use HTTPS.",
        )


def _validate_pwa_score(score: int) -> None:
    if score < MIN_LIGHTHOUSE_PWA_SCORE:
        raise F34DomainError(
            400,
            "R30_F34_PWA_SCORE_BELOW_GATE",
            f"Lighthouse PWA score {score} is below minimum gate {MIN_LIGHTHOUSE_PWA_SCORE}.",
            {"pwa_score": score, "min_required": MIN_LIGHTHOUSE_PWA_SCORE},
        )


def build_cloudevent(
    event_id: str,
    tenant_id: str,
    subject: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f34",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize_cursor(
    cursor: RjGammaMobileSyncCursorsF34,
    mutations: list[RjGammaMobileMutationsF34],
) -> dict[str, Any]:
    sorted_muts = sorted(mutations, key=lambda m: (m.client_seq, m.id))
    return {
        "schema_version": SCHEMA_VERSION,
        "id": cursor.id,
        "cursor_id": cursor.id,
        "tenant_id": cursor.tenant_id,
        "status": cursor.status,
        "version": cursor.version,
        "device_id": cursor.device_id,
        "cursor_seq": cursor.cursor_seq,
        "push_endpoint_hash": cursor.push_endpoint_hash,
        "pwa_score": cursor.pwa_score,
        "payload_hash": cursor.payload_hash,
        "audit_checksum": cursor.audit_checksum,
        "degraded_fallback_used": cursor.degraded_fallback_used,
        "mutations": [
            {
                "id": m.id,
                "cursor_id": m.cursor_id,
                "client_seq": m.client_seq,
                "entity_ref": m.entity_ref,
                "op_type": m.op_type,
                "replayed": m.replayed,
                "created_at": m.created_at,
            }
            for m in sorted_muts
        ],
        "cloudevent": build_cloudevent(
            f"evt-{cursor.id}-v{cursor.version}",
            cursor.tenant_id,
            cursor.id,
            {
                "cursor_id": cursor.id,
                "device_id": cursor.device_id,
                "cursor_seq": cursor.cursor_seq,
                "pwa_score": cursor.pwa_score,
                "status": cursor.status,
                "replayed_count": sum(1 for m in sorted_muts if m.replayed),
            },
        ),
        "created_at": cursor.created_at,
        "updated_at": cursor.updated_at,
    }


class OfflinePwaSyncService:
    async def create_cursor(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: PwaSyncCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F34_RATE_LIMITER.allow(tenant_id):
            raise F34DomainError(
                429,
                "R30_F34_RATE_LIMITED",
                "Per-tenant PWA sync rate limit exceeded.",
            )
        _validate_push_endpoint(req.push_endpoint)
        _validate_pwa_score(req.pwa_score)

        existing = (
            await session.execute(
                select(RjGammaMobileSyncCursorsF34).where(
                    RjGammaMobileSyncCursorsF34.tenant_id == tenant_id,
                    RjGammaMobileSyncCursorsF34.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            muts = (
                await session.execute(
                    select(RjGammaMobileMutationsF34).where(
                        RjGammaMobileMutationsF34.tenant_id == tenant_id,
                        RjGammaMobileMutationsF34.cursor_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_cursor(existing, list(muts)), False

        degraded = F34_CIRCUIT_BREAKER.is_open(tenant_id)
        status = "DEGRADED" if degraded else "SYNCED"
        endpoint_hash = hash_push_endpoint(req.push_endpoint)

        canonical_payload = {
            "device_id": req.device_id,
            "push_endpoint_hash": endpoint_hash,
            "pwa_score": req.pwa_score,
            "initial_cursor_seq": req.initial_cursor_seq,
            "pending_mutations": [m.model_dump() for m in req.pending_mutations],
        }
        canonical = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)

        now_iso = datetime.now(UTC).isoformat()
        cursor_id = f"pwa-{uuid.uuid4().hex[:12]}"
        cursor_seq = req.initial_cursor_seq

        orm_muts: list[RjGammaMobileMutationsF34] = []
        for idx, item in enumerate(sorted(req.pending_mutations, key=lambda m: m.client_seq)):
            replayed = not degraded and item.client_seq > cursor_seq
            if replayed:
                cursor_seq = item.client_seq
            orm_mut = RjGammaMobileMutationsF34(
                id=f"mut-{cursor_id}-{idx}-{uuid.uuid4().hex[:6]}",
                cursor_id=cursor_id,
                tenant_id=tenant_id,
                client_seq=item.client_seq,
                entity_ref=item.entity_ref,
                op_type=item.op_type,
                replayed=replayed,
                created_at=now_iso,
            )
            orm_muts.append(orm_mut)

        cursor = RjGammaMobileSyncCursorsF34(
            id=cursor_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=status,
            version=1,
            device_id=req.device_id,
            cursor_seq=cursor_seq,
            push_endpoint_hash=endpoint_hash,
            pwa_score=req.pwa_score,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(cursor)
        for orm_mut in orm_muts:
            session.add(orm_mut)
        await session.commit()
        return _serialize_cursor(cursor, orm_muts), True

    async def list_cursors(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaMobileSyncCursorsF34).where(
                    RjGammaMobileSyncCursorsF34.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        return [_serialize_cursor(r, []) for r in rows]

    async def get_cursor(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        cursor_id: str,
    ) -> dict[str, Any]:
        cursor = (
            await session.execute(
                select(RjGammaMobileSyncCursorsF34).where(
                    RjGammaMobileSyncCursorsF34.id == cursor_id,
                    RjGammaMobileSyncCursorsF34.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if cursor is None:
            raise F34DomainError(
                404,
                "R30_F34_NOT_FOUND",
                f"Sync cursor '{cursor_id}' not found.",
            )
        muts = (
            await session.execute(
                select(RjGammaMobileMutationsF34).where(
                    RjGammaMobileMutationsF34.tenant_id == tenant_id,
                    RjGammaMobileMutationsF34.cursor_id == cursor_id,
                )
            )
        ).scalars().all()
        return _serialize_cursor(cursor, list(muts))

    async def patch_cursor(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        cursor_id: str,
        req: PwaSyncPatchRequest,
    ) -> dict[str, Any]:
        if not F34_RATE_LIMITER.allow(tenant_id):
            raise F34DomainError(
                429,
                "R30_F34_RATE_LIMITED",
                "Per-tenant PWA sync rate limit exceeded.",
            )
        cursor = (
            await session.execute(
                select(RjGammaMobileSyncCursorsF34).where(
                    RjGammaMobileSyncCursorsF34.id == cursor_id,
                    RjGammaMobileSyncCursorsF34.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if cursor is None:
            raise F34DomainError(
                404,
                "R30_F34_NOT_FOUND",
                f"Sync cursor '{cursor_id}' not found.",
            )
        if cursor.version != req.expected_version:
            raise F34DomainError(
                409,
                "R30_F34_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {cursor.version}.",
            )
        if req.push_endpoint is not None:
            _validate_push_endpoint(req.push_endpoint)
            cursor.push_endpoint_hash = hash_push_endpoint(req.push_endpoint)
        if req.pwa_score is not None:
            _validate_pwa_score(req.pwa_score)
            cursor.pwa_score = req.pwa_score
        if req.status is not None:
            cursor.status = req.status
        cursor.version += 1
        cursor.updated_at = datetime.now(UTC).isoformat()
        cursor.audit_checksum = compute_hmac_checksum(
            tenant_id,
            cursor.idempotency_key,
            cursor.status,
            cursor.payload_hash,
        )
        session.add(cursor)
        await session.commit()
        return await self.get_cursor(session, tenant_id=tenant_id, cursor_id=cursor_id)

    async def replay_queue(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        cursor_id: str,
        req: PwaReplayQueueRequest,
    ) -> dict[str, Any]:
        if not F34_RATE_LIMITER.allow(tenant_id):
            raise F34DomainError(
                429,
                "R30_F34_RATE_LIMITED",
                "Per-tenant PWA sync rate limit exceeded.",
            )
        cursor = (
            await session.execute(
                select(RjGammaMobileSyncCursorsF34).where(
                    RjGammaMobileSyncCursorsF34.id == cursor_id,
                    RjGammaMobileSyncCursorsF34.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if cursor is None:
            raise F34DomainError(
                404,
                "R30_F34_NOT_FOUND",
                f"Sync cursor '{cursor_id}' not found.",
            )

        degraded = F34_CIRCUIT_BREAKER.is_open(tenant_id)
        now_iso = datetime.now(UTC).isoformat()
        replayed_count = 0
        skipped_count = 0

        for idx, item in enumerate(sorted(req.mutations, key=lambda m: m.client_seq)):
            if not degraded and item.client_seq > cursor.cursor_seq:
                cursor.cursor_seq = item.client_seq
                replayed = True
                replayed_count += 1
            else:
                replayed = False
                skipped_count += 1
            session.add(
                RjGammaMobileMutationsF34(
                    id=f"mut-{cursor_id}-v{cursor.version + 1}-{idx}-{uuid.uuid4().hex[:6]}",
                    cursor_id=cursor_id,
                    tenant_id=tenant_id,
                    client_seq=item.client_seq,
                    entity_ref=item.entity_ref,
                    op_type=item.op_type,
                    replayed=replayed,
                    created_at=now_iso,
                )
            )

        cursor.degraded_fallback_used = degraded
        cursor.status = "DEGRADED" if degraded else "SYNCED"
        cursor.version += 1
        cursor.updated_at = now_iso
        cursor.audit_checksum = compute_hmac_checksum(
            tenant_id,
            cursor.idempotency_key,
            cursor.status,
            cursor.payload_hash,
        )
        session.add(cursor)
        await session.commit()

        result = await self.get_cursor(session, tenant_id=tenant_id, cursor_id=cursor_id)
        result["replayed_in_batch"] = replayed_count
        result["skipped_in_batch"] = skipped_count
        return result

    async def delete_cursor(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        cursor_id: str,
    ) -> dict[str, Any]:
        cursor = (
            await session.execute(
                select(RjGammaMobileSyncCursorsF34).where(
                    RjGammaMobileSyncCursorsF34.id == cursor_id,
                    RjGammaMobileSyncCursorsF34.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if cursor is None:
            raise F34DomainError(
                404,
                "R30_F34_NOT_FOUND",
                f"Sync cursor '{cursor_id}' not found.",
            )
        await session.execute(
            delete(RjGammaMobileMutationsF34).where(
                RjGammaMobileMutationsF34.tenant_id == tenant_id,
                RjGammaMobileMutationsF34.cursor_id == cursor_id,
            )
        )
        await session.delete(cursor)
        await session.commit()
        return {"deleted": True, "cursor_id": cursor_id, "schema_version": SCHEMA_VERSION}
