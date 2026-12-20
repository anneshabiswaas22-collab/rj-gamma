"""Layer 2 production domain engine for R30-F39 (Standalone Desktop Application)."""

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

from models.sql.r30_f39_standalone_desktop import (
    RjGammaDesktopDeviceSyncF39,
    RjGammaDesktopWatcherEventF39,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "internal.core.v1"
CONTRACT_VERSION = "contracts.desktop.shell.v1"
EVENT_TYPE = "com.atelier.r30.standalone_desktop_application.v1"

PlatformOS = Literal["macos", "windows", "linux"]
DeviceStatus = Literal["SYNCED", "SYNCING", "PAUSED", "OFFLINE", "DEGRADED"]
WatcherEventKind = Literal["created", "modified", "deleted", "renamed"]


class F39DomainError(Exception):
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
        raise F39DomainError(500, "R30_F39_SECRET_UNCONFIGURED", "RJ_GAMMA_SIGNING_SECRET is required in production.")
    return b"rj-gamma-dev-nonprod-f39-key-32b"


def compute_hmac_checksum(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    delta_cursor: int,
    payload_hash: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{delta_cursor}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    expected: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    delta_cursor: int,
    payload_hash: str,
) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, delta_cursor, payload_hash)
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


F39_CIRCUIT_BREAKER = TenantCircuitBreaker(threshold=5, window_seconds=30.0)
F39_RATE_LIMITER = TenantTokenBucketLimiter(capacity=60, refill_per_sec=30.0)


class WatcherEventInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_hash_sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    event_kind: WatcherEventKind = "modified"


class DesktopDeviceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform_os: PlatformOS
    app_version: str = Field(min_length=1, max_length=64)
    airgapped_mode: bool = False
    delta_cursor: int = Field(default=0, ge=0)
    keychain_bound: bool = True
    watcher_events: list[WatcherEventInput] = Field(default_factory=list, max_length=200)


class DesktopDevicePatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: DeviceStatus | None = None
    airgapped_mode: bool | None = None
    keychain_bound: bool | None = None
    app_version: str | None = Field(default=None, min_length=1, max_length=64)


class DesktopDeltaSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(default=None, ge=1)
    remote_cursor: int = Field(default=0, ge=0)
    events: list[WatcherEventInput] = Field(default_factory=list, max_length=200)


def compute_delta_conflict_diff(
    *,
    local_cursor: int,
    remote_cursor: int,
    pending_hashes: list[str],
    existing_hashes: set[str],
) -> dict[str, Any]:
    """Deterministically compute reconciliation order and conflict diff between local & remote cursors."""
    deduped_new = sorted({h for h in pending_hashes if h not in existing_hashes})
    overlapping = sorted({h for h in pending_hashes if h in existing_hashes})
    cursor_skew = remote_cursor - local_cursor
    has_conflict = cursor_skew > 0 or bool(overlapping)
    strategy = "remote_rebase_then_merge" if cursor_skew > 0 else ("dedupe_skip" if overlapping else "fast_forward")
    new_cursor = max(local_cursor, remote_cursor) + len(deduped_new)
    return {
        "contract_version": CONTRACT_VERSION,
        "local_cursor": local_cursor,
        "remote_cursor": remote_cursor,
        "cursor_skew": cursor_skew,
        "has_conflict": has_conflict,
        "resolution_strategy": strategy,
        "new_hashes": deduped_new,
        "overlapping_hashes": overlapping,
        "new_delta_cursor": new_cursor,
    }


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f39",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize_device(
    device: RjGammaDesktopDeviceSyncF39,
    events: list[RjGammaDesktopWatcherEventF39],
    sync_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "contract_version": CONTRACT_VERSION,
        "id": device.id,
        "device_id": device.id,
        "tenant_id": device.tenant_id,
        "status": device.status,
        "version": device.version,
        "platform_os": device.platform_os,
        "app_version": device.app_version,
        "airgapped_mode": device.airgapped_mode,
        "delta_cursor": device.delta_cursor,
        "keychain_bound": device.keychain_bound,
        "payload_hash": device.payload_hash,
        "audit_checksum": device.audit_checksum,
        "degraded_fallback_used": device.degraded_fallback_used,
        "watcher_events": [
            {
                "id": ev.id,
                "file_hash_sha256": ev.file_hash_sha256,
                "event_kind": ev.event_kind,
                "reconciled": ev.reconciled,
                "created_at": ev.created_at,
            }
            for ev in sorted(events, key=lambda x: (x.created_at, x.id))
        ],
        "cloudevent": build_cloudevent(
            f"evt-{device.id}-v{device.version}",
            device.tenant_id,
            device.id,
            {
                "device_id": device.id,
                "platform_os": device.platform_os,
                "delta_cursor": device.delta_cursor,
                "status": device.status,
            },
        ),
        "created_at": device.created_at,
        "updated_at": device.updated_at,
    }
    if sync_summary is not None:
        payload["sync_summary"] = sync_summary
    return payload


class StandaloneDesktopProductionService:
    async def create_device(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: DesktopDeviceCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F39_RATE_LIMITER.allow(tenant_id):
            raise F39DomainError(429, "R30_F39_RATE_LIMITED", "Per-tenant desktop sync rate limit exceeded.")

        existing = (
            await session.execute(
                select(RjGammaDesktopDeviceSyncF39).where(
                    RjGammaDesktopDeviceSyncF39.tenant_id == tenant_id,
                    RjGammaDesktopDeviceSyncF39.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            events = (
                await session.execute(
                    select(RjGammaDesktopWatcherEventF39).where(
                        RjGammaDesktopWatcherEventF39.tenant_id == tenant_id,
                        RjGammaDesktopWatcherEventF39.device_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_device(existing, list(events)), False

        degraded = F39_CIRCUIT_BREAKER.is_open(tenant_id)
        status: DeviceStatus = "DEGRADED" if degraded else ("OFFLINE" if req.airgapped_mode else "SYNCED")
        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        now_iso = datetime.now(UTC).isoformat()
        device_id = f"dsk-{uuid.uuid4().hex[:12]}"

        # Deduplicate initial watched-folder events by lowercase SHA-256 hash.
        seen_hashes: set[str] = set()
        orm_events: list[RjGammaDesktopWatcherEventF39] = []
        for idx, ev in enumerate(req.watcher_events):
            digest = ev.file_hash_sha256.lower()
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)
            orm_events.append(
                RjGammaDesktopWatcherEventF39(
                    id=f"wev-{device_id}-{idx}-{uuid.uuid4().hex[:6]}",
                    device_id=device_id,
                    tenant_id=tenant_id,
                    file_hash_sha256=digest,
                    event_kind=ev.event_kind,
                    reconciled=False,
                    created_at=now_iso,
                )
            )

        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, req.delta_cursor, payload_hash)
        device = RjGammaDesktopDeviceSyncF39(
            id=device_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=status,
            version=1,
            platform_os=req.platform_os,
            app_version=req.app_version,
            airgapped_mode=req.airgapped_mode,
            delta_cursor=req.delta_cursor,
            keychain_bound=req.keychain_bound,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(device)
        for ev_row in orm_events:
            session.add(ev_row)
        await session.commit()
        return _serialize_device(device, orm_events), True

    async def list_devices(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaDesktopDeviceSyncF39).where(RjGammaDesktopDeviceSyncF39.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [_serialize_device(r, []) for r in rows]

    async def get_device(self, session: AsyncSession, *, tenant_id: str, device_id: str) -> dict[str, Any]:
        device = (
            await session.execute(
                select(RjGammaDesktopDeviceSyncF39).where(
                    RjGammaDesktopDeviceSyncF39.id == device_id,
                    RjGammaDesktopDeviceSyncF39.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if device is None:
            raise F39DomainError(404, "R30_F39_NOT_FOUND", f"Desktop device '{device_id}' not found.")
        events = (
            await session.execute(
                select(RjGammaDesktopWatcherEventF39).where(
                    RjGammaDesktopWatcherEventF39.tenant_id == tenant_id,
                    RjGammaDesktopWatcherEventF39.device_id == device_id,
                )
            )
        ).scalars().all()
        return _serialize_device(device, list(events))

    async def patch_device(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        device_id: str,
        req: DesktopDevicePatchRequest,
    ) -> dict[str, Any]:
        device = (
            await session.execute(
                select(RjGammaDesktopDeviceSyncF39).where(
                    RjGammaDesktopDeviceSyncF39.id == device_id,
                    RjGammaDesktopDeviceSyncF39.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if device is None:
            raise F39DomainError(404, "R30_F39_NOT_FOUND", f"Desktop device '{device_id}' not found.")
        if device.version != req.expected_version:
            raise F39DomainError(
                409,
                "R30_F39_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {device.version}.",
            )
        if req.status is not None:
            device.status = req.status
        if req.airgapped_mode is not None:
            device.airgapped_mode = req.airgapped_mode
        if req.keychain_bound is not None:
            device.keychain_bound = req.keychain_bound
        if req.app_version is not None:
            device.app_version = req.app_version
        device.version += 1
        device.updated_at = datetime.now(UTC).isoformat()
        device.audit_checksum = compute_hmac_checksum(
            tenant_id,
            device.idempotency_key,
            device.status,
            device.delta_cursor,
            device.payload_hash,
        )
        session.add(device)
        await session.commit()
        return await self.get_device(session, tenant_id=tenant_id, device_id=device_id)

    async def sync_delta(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        device_id: str,
        req: DesktopDeltaSyncRequest,
    ) -> dict[str, Any]:
        if not F39_RATE_LIMITER.allow(tenant_id):
            raise F39DomainError(429, "R30_F39_RATE_LIMITED", "Per-tenant desktop sync rate limit exceeded.")

        device = (
            await session.execute(
                select(RjGammaDesktopDeviceSyncF39).where(
                    RjGammaDesktopDeviceSyncF39.id == device_id,
                    RjGammaDesktopDeviceSyncF39.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if device is None:
            raise F39DomainError(404, "R30_F39_NOT_FOUND", f"Desktop device '{device_id}' not found.")
        if req.expected_version is not None and device.version != req.expected_version:
            raise F39DomainError(
                409,
                "R30_F39_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {device.version}.",
            )

        existing_events = list(
            (
                await session.execute(
                    select(RjGammaDesktopWatcherEventF39).where(
                        RjGammaDesktopWatcherEventF39.tenant_id == tenant_id,
                        RjGammaDesktopWatcherEventF39.device_id == device_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_hashes = {ev.file_hash_sha256.lower() for ev in existing_events}
        incoming_hashes = [ev.file_hash_sha256.lower() for ev in req.events]
        conflict_diff = compute_delta_conflict_diff(
            local_cursor=device.delta_cursor,
            remote_cursor=req.remote_cursor,
            pending_hashes=incoming_hashes,
            existing_hashes=existing_hashes,
        )

        now_iso = datetime.now(UTC).isoformat()
        deduped_count = 0
        seen_in_batch: set[str] = set()
        new_events: list[RjGammaDesktopWatcherEventF39] = []
        for idx, ev in enumerate(req.events):
            digest = ev.file_hash_sha256.lower()
            if digest in existing_hashes or digest in seen_in_batch:
                deduped_count += 1
                continue
            seen_in_batch.add(digest)
            row = RjGammaDesktopWatcherEventF39(
                id=f"wev-{device_id}-s{idx}-{uuid.uuid4().hex[:6]}",
                device_id=device_id,
                tenant_id=tenant_id,
                file_hash_sha256=digest,
                event_kind=ev.event_kind,
                reconciled=True,
                created_at=now_iso,
            )
            session.add(row)
            new_events.append(row)

        reconciled_existing = 0
        for ev_row in existing_events:
            if not ev_row.reconciled:
                ev_row.reconciled = True
                session.add(ev_row)
                reconciled_existing += 1

        degraded = F39_CIRCUIT_BREAKER.is_open(tenant_id)
        reconciled_total = reconciled_existing + len(new_events)
        device.delta_cursor = max(device.delta_cursor, req.remote_cursor) + reconciled_total
        device.status = "DEGRADED" if degraded else "SYNCED"
        device.degraded_fallback_used = device.degraded_fallback_used or degraded
        device.version += 1
        device.updated_at = now_iso
        device.audit_checksum = compute_hmac_checksum(
            tenant_id,
            device.idempotency_key,
            device.status,
            device.delta_cursor,
            device.payload_hash,
        )
        session.add(device)
        await session.commit()

        conflict_diff["new_delta_cursor"] = device.delta_cursor
        summary = {
            "reconciled_count": reconciled_total,
            "deduped_count": deduped_count,
            "conflict_diff": conflict_diff,
            "delta_cursor": device.delta_cursor,
        }
        return _serialize_device(device, [*existing_events, *new_events], sync_summary=summary)

    async def delete_device(self, session: AsyncSession, *, tenant_id: str, device_id: str) -> dict[str, Any]:
        device = (
            await session.execute(
                select(RjGammaDesktopDeviceSyncF39).where(
                    RjGammaDesktopDeviceSyncF39.id == device_id,
                    RjGammaDesktopDeviceSyncF39.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if device is None:
            raise F39DomainError(404, "R30_F39_NOT_FOUND", f"Desktop device '{device_id}' not found.")
        await session.execute(
            delete(RjGammaDesktopWatcherEventF39).where(
                RjGammaDesktopWatcherEventF39.tenant_id == tenant_id,
                RjGammaDesktopWatcherEventF39.device_id == device_id,
            )
        )
        await session.delete(device)
        await session.commit()
        return {"deleted": True, "device_id": device_id, "schema_version": SCHEMA_VERSION}
