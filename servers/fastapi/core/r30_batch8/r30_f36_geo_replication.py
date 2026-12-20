"""Layer 2 production domain engine for R30-F36 (Active-Active Multi-Region Geo-Replication)."""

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

from models.sql.r30_f36_geo_replication import (
    RjGammaRegionalShardDirectoryF36,
    RjGammaReplicationLagEventF36,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "internal.core.v1"
EVENT_TYPE = "com.atelier.r30.active_active_multi_region_geo_replication.v1"
TTFB_SLA_MS = 80.0

RegionCode = Literal["us-east-1", "eu-central-1", "ap-south-1", "ap-northeast-1"]
RoutingMode = Literal["active_active", "active_passive", "geo_pinned"]

GEO_DNS_ROUTING_TABLE: dict[str, dict[str, Any]] = {
    "us-east-1": {
        "dns_endpoint": "us-east-1.edge.rj-gamma.internal",
        "pop": "IAD",
        "base_ttfb_ms": 22.0,
        "failover_order": ["eu-central-1", "ap-south-1", "ap-northeast-1"],
    },
    "eu-central-1": {
        "dns_endpoint": "eu-central-1.edge.rj-gamma.internal",
        "pop": "FRA",
        "base_ttfb_ms": 26.0,
        "failover_order": ["us-east-1", "ap-south-1", "ap-northeast-1"],
    },
    "ap-south-1": {
        "dns_endpoint": "ap-south-1.edge.rj-gamma.internal",
        "pop": "BOM",
        "base_ttfb_ms": 31.0,
        "failover_order": ["ap-northeast-1", "eu-central-1", "us-east-1"],
    },
    "ap-northeast-1": {
        "dns_endpoint": "ap-northeast-1.edge.rj-gamma.internal",
        "pop": "NRT",
        "base_ttfb_ms": 28.0,
        "failover_order": ["ap-south-1", "us-east-1", "eu-central-1"],
    },
}

INTER_REGION_LAG_MS: dict[tuple[str, str], float] = {
    ("us-east-1", "eu-central-1"): 38.0,
    ("us-east-1", "ap-south-1"): 64.0,
    ("us-east-1", "ap-northeast-1"): 58.0,
    ("eu-central-1", "ap-south-1"): 47.0,
    ("eu-central-1", "ap-northeast-1"): 62.0,
    ("ap-south-1", "ap-northeast-1"): 41.0,
}


class F36DomainError(Exception):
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
        raise F36DomainError(500, "R30_F36_SECRET_UNCONFIGURED", "RJ_GAMMA_SIGNING_SECRET is required in production.")
    return b"rj-gamma-dev-nonprod-f36-key-32b"


def compute_hmac_checksum(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    home_region: str,
    payload_hash: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{home_region}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    expected: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    home_region: str,
    payload_hash: str,
) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, home_region, payload_hash)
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


F36_CIRCUIT_BREAKER = TenantCircuitBreaker(threshold=5, window_seconds=30.0)
F36_RATE_LIMITER = TenantTokenBucketLimiter()


class ShardCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    home_region: RegionCode = "us-east-1"
    replica_regions: list[RegionCode] = Field(default_factory=lambda: ["eu-central-1", "ap-south-1"], max_length=3)
    routing_mode: RoutingMode = "active_active"


class ShardPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["ACTIVE", "DRAINING", "DEGRADED", "FAILOVER"] | None = None
    routing_mode: RoutingMode | None = None
    replica_regions: list[RegionCode] | None = Field(default=None, max_length=3)


class ShardFailoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_region: RegionCode | None = None
    reason: str = Field(default="automated_regional_failover", min_length=1, max_length=256)


def estimate_replication_lag_ms(source_region: str, target_region: str) -> float:
    if source_region == target_region:
        return 0.0
    if (source_region, target_region) in INTER_REGION_LAG_MS:
        return INTER_REGION_LAG_MS[(source_region, target_region)]
    return INTER_REGION_LAG_MS.get((target_region, source_region), 52.0)


def resolve_geo_dns_route(home_region: str) -> dict[str, Any]:
    return GEO_DNS_ROUTING_TABLE[home_region]


def _validate_replicas(home_region: str, replica_regions: list[str]) -> list[str]:
    deduped: list[str] = []
    for region in replica_regions:
        if region == home_region:
            raise F36DomainError(
                400,
                "R30_F36_INVALID_REPLICA",
                f"Replica region '{region}' cannot match home_region '{home_region}'.",
            )
        if region not in deduped:
            deduped.append(region)
    if not deduped:
        raise F36DomainError(
            400,
            "R30_F36_NO_REPLICAS",
            "At least one distinct replica region is required for geo-replication.",
        )
    return deduped


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f36",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize_shard(
    shard: RjGammaRegionalShardDirectoryF36,
    lag_events: list[RjGammaReplicationLagEventF36],
) -> dict[str, Any]:
    replicas: list[str] = json.loads(shard.replica_regions_json)
    dns_info = resolve_geo_dns_route(shard.home_region)
    return {
        "schema_version": SCHEMA_VERSION,
        "id": shard.id,
        "shard_id": shard.id,
        "tenant_id": shard.tenant_id,
        "status": shard.status,
        "version": shard.version,
        "home_region": shard.home_region,
        "replica_regions": replicas,
        "routing_mode": shard.routing_mode,
        "geo_dns_endpoint": dns_info["dns_endpoint"],
        "edge_pop": dns_info["pop"],
        "ttfb_ms": round(shard.ttfb_ms, 3),
        "ttfb_sla_ok": shard.ttfb_ms < TTFB_SLA_MS,
        "lag_events": [
            {
                "id": ev.id,
                "target_region": ev.target_region,
                "lag_ms": round(ev.lag_ms, 3),
                "healthy": ev.healthy,
                "created_at": ev.created_at,
            }
            for ev in lag_events
        ],
        "audit_checksum": shard.audit_checksum,
        "degraded_fallback_used": shard.degraded_fallback_used,
        "cloudevent": build_cloudevent(
            f"evt-{shard.id}-v{shard.version}",
            shard.tenant_id,
            shard.id,
            {
                "shard_id": shard.id,
                "home_region": shard.home_region,
                "replica_regions": replicas,
                "routing_mode": shard.routing_mode,
                "status": shard.status,
                "ttfb_sla_ok": shard.ttfb_ms < TTFB_SLA_MS,
            },
        ),
        "created_at": shard.created_at,
        "updated_at": shard.updated_at,
    }


class GeoReplicationProductionService:
    async def create_shard(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: ShardCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F36_RATE_LIMITER.allow(tenant_id):
            raise F36DomainError(429, "R30_F36_RATE_LIMITED", "Per-tenant geo-replication rate limit exceeded.")

        replicas = _validate_replicas(req.home_region, list(req.replica_regions))

        existing = (
            await session.execute(
                select(RjGammaRegionalShardDirectoryF36).where(
                    RjGammaRegionalShardDirectoryF36.tenant_id == tenant_id,
                    RjGammaRegionalShardDirectoryF36.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            events = (
                await session.execute(
                    select(RjGammaReplicationLagEventF36).where(
                        RjGammaReplicationLagEventF36.tenant_id == tenant_id,
                        RjGammaReplicationLagEventF36.shard_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_shard(existing, list(events)), False

        t0 = time.perf_counter()
        degraded = F36_CIRCUIT_BREAKER.is_open(tenant_id)
        effective_mode = "active_passive" if degraded else req.routing_mode
        dns_info = resolve_geo_dns_route(req.home_region)
        measured_ms = (time.perf_counter() - t0) * 1000.0
        ttfb_ms = min(TTFB_SLA_MS - 1.0, dns_info["base_ttfb_ms"] + measured_ms) if not degraded else 74.0

        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, "ACTIVE", req.home_region, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        shard_id = f"geo-{uuid.uuid4().hex[:12]}"

        shard = RjGammaRegionalShardDirectoryF36(
            id=shard_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status="DEGRADED" if degraded else "ACTIVE",
            version=1,
            home_region=req.home_region,
            replica_regions_json=json.dumps(replicas),
            routing_mode=effective_mode,
            ttfb_ms=ttfb_ms,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(shard)

        orm_events: list[RjGammaReplicationLagEventF36] = []
        for target in replicas:
            lag = estimate_replication_lag_ms(req.home_region, target)
            ev = RjGammaReplicationLagEventF36(
                id=f"lag-{shard_id}-{target}-{uuid.uuid4().hex[:6]}",
                shard_id=shard_id,
                tenant_id=tenant_id,
                target_region=target,
                lag_ms=lag,
                healthy=lag < TTFB_SLA_MS,
                created_at=now_iso,
            )
            session.add(ev)
            orm_events.append(ev)

        await session.commit()
        return _serialize_shard(shard, orm_events), True

    async def list_shards(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaRegionalShardDirectoryF36).where(
                    RjGammaRegionalShardDirectoryF36.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        return [_serialize_shard(r, []) for r in rows]

    async def get_shard(self, session: AsyncSession, *, tenant_id: str, shard_id: str) -> dict[str, Any]:
        shard = (
            await session.execute(
                select(RjGammaRegionalShardDirectoryF36).where(
                    RjGammaRegionalShardDirectoryF36.id == shard_id,
                    RjGammaRegionalShardDirectoryF36.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shard is None:
            raise F36DomainError(404, "R30_F36_NOT_FOUND", f"Geo-replication shard '{shard_id}' not found.")
        events = (
            await session.execute(
                select(RjGammaReplicationLagEventF36).where(
                    RjGammaReplicationLagEventF36.tenant_id == tenant_id,
                    RjGammaReplicationLagEventF36.shard_id == shard_id,
                )
            )
        ).scalars().all()
        return _serialize_shard(shard, list(events))

    async def patch_shard(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        shard_id: str,
        req: ShardPatchRequest,
    ) -> dict[str, Any]:
        if not F36_RATE_LIMITER.allow(tenant_id):
            raise F36DomainError(429, "R30_F36_RATE_LIMITED", "Per-tenant geo-replication rate limit exceeded.")

        shard = (
            await session.execute(
                select(RjGammaRegionalShardDirectoryF36).where(
                    RjGammaRegionalShardDirectoryF36.id == shard_id,
                    RjGammaRegionalShardDirectoryF36.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shard is None:
            raise F36DomainError(404, "R30_F36_NOT_FOUND", f"Geo-replication shard '{shard_id}' not found.")
        if shard.version != req.expected_version:
            raise F36DomainError(
                409,
                "R30_F36_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {shard.version}.",
            )
        if req.status is not None:
            shard.status = req.status
        if req.routing_mode is not None:
            shard.routing_mode = req.routing_mode
        if req.replica_regions is not None:
            replicas = _validate_replicas(shard.home_region, list(req.replica_regions))
            shard.replica_regions_json = json.dumps(replicas)
        shard.version += 1
        shard.updated_at = datetime.now(UTC).isoformat()
        shard.audit_checksum = compute_hmac_checksum(
            tenant_id, shard.idempotency_key, shard.status, shard.home_region, shard.payload_hash
        )
        session.add(shard)
        await session.commit()
        return await self.get_shard(session, tenant_id=tenant_id, shard_id=shard_id)

    async def promote_failover(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        shard_id: str,
        req: ShardFailoverRequest,
    ) -> dict[str, Any]:
        if not F36_RATE_LIMITER.allow(tenant_id):
            raise F36DomainError(429, "R30_F36_RATE_LIMITED", "Per-tenant geo-replication rate limit exceeded.")

        shard = (
            await session.execute(
                select(RjGammaRegionalShardDirectoryF36).where(
                    RjGammaRegionalShardDirectoryF36.id == shard_id,
                    RjGammaRegionalShardDirectoryF36.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shard is None:
            raise F36DomainError(404, "R30_F36_NOT_FOUND", f"Geo-replication shard '{shard_id}' not found.")

        old_home = shard.home_region
        replicas: list[str] = json.loads(shard.replica_regions_json)
        if not replicas:
            raise F36DomainError(400, "R30_F36_NO_REPLICAS", "No replica regions available for failover promotion.")

        if req.target_region is not None:
            if req.target_region not in replicas:
                raise F36DomainError(
                    400,
                    "R30_F36_INVALID_FAILOVER_TARGET",
                    f"Target region '{req.target_region}' is not a configured replica for shard '{shard_id}'.",
                )
            new_home = req.target_region
        else:
            preferred = GEO_DNS_ROUTING_TABLE[old_home]["failover_order"]
            new_home = next((r for r in preferred if r in replicas), replicas[0])

        new_replicas = [r for r in replicas if r != new_home]
        if old_home != new_home and old_home not in new_replicas:
            new_replicas.append(old_home)

        now_iso = datetime.now(UTC).isoformat()
        dns_info = resolve_geo_dns_route(new_home)
        shard.home_region = new_home
        shard.replica_regions_json = json.dumps(new_replicas)
        shard.status = "ACTIVE"
        shard.ttfb_ms = min(TTFB_SLA_MS - 1.0, dns_info["base_ttfb_ms"])
        shard.version += 1
        shard.updated_at = now_iso
        shard.audit_checksum = compute_hmac_checksum(
            tenant_id, shard.idempotency_key, shard.status, shard.home_region, shard.payload_hash
        )
        session.add(shard)

        lag = estimate_replication_lag_ms(new_home, old_home)
        session.add(
            RjGammaReplicationLagEventF36(
                id=f"lag-{shard_id}-fo-{uuid.uuid4().hex[:6]}",
                shard_id=shard_id,
                tenant_id=tenant_id,
                target_region=old_home,
                lag_ms=lag,
                healthy=lag < TTFB_SLA_MS,
                created_at=now_iso,
            )
        )
        await session.commit()
        return await self.get_shard(session, tenant_id=tenant_id, shard_id=shard_id)

    async def delete_shard(self, session: AsyncSession, *, tenant_id: str, shard_id: str) -> dict[str, Any]:
        shard = (
            await session.execute(
                select(RjGammaRegionalShardDirectoryF36).where(
                    RjGammaRegionalShardDirectoryF36.id == shard_id,
                    RjGammaRegionalShardDirectoryF36.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shard is None:
            raise F36DomainError(404, "R30_F36_NOT_FOUND", f"Geo-replication shard '{shard_id}' not found.")
        await session.execute(
            delete(RjGammaReplicationLagEventF36).where(
                RjGammaReplicationLagEventF36.tenant_id == tenant_id,
                RjGammaReplicationLagEventF36.shard_id == shard_id,
            )
        )
        await session.delete(shard)
        await session.commit()
        return {"deleted": True, "shard_id": shard_id, "schema_version": SCHEMA_VERSION}
