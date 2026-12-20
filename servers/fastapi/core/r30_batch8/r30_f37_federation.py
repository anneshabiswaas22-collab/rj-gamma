"""Layer 2 production domain engine for R30-F37 (Cross-Org Federated Sharing & Data Marketplace)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f37_federation import (
    RjGammaEcosystemFederationLinksF37,
    RjGammaFederationListingF37,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "internal.core.v1"
EVENT_TYPE = "com.atelier.r30.cross_org_federated_sharing_data_marketplace.v1"
HANDSHAKE_SLA_MS = 50.0

CapabilityName = Literal["decks:read", "templates:import", "themes:share", "datasets:query"]
SUPPORTED_CAPABILITIES: tuple[CapabilityName, ...] = (
    "decks:read",
    "templates:import",
    "themes:share",
    "datasets:query",
)


class F37DomainError(Exception):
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
        raise F37DomainError(500, "R30_F37_SECRET_UNCONFIGURED", "RJ_GAMMA_SIGNING_SECRET is required in production.")
    return b"rj-gamma-dev-nonprod-f37-key-32b"


def hash_negotiated_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of a federation handshake token; raw tokens are never stored."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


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


F37_CIRCUIT_BREAKER = TenantCircuitBreaker(threshold=5, window_seconds=30.0)
F37_RATE_LIMITER = TenantTokenBucketLimiter(capacity=60, refill_per_sec=30.0)


class FederationListingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_slug: str = Field(min_length=2, max_length=128)
    license_tier: Literal["community", "team", "enterprise"] = "team"
    active: bool = True


class FederationLinkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_org_id: str = Field(min_length=2, max_length=128)
    requested_capabilities: list[CapabilityName] = Field(min_length=1, max_length=4)
    handshake_token: str | None = Field(default=None, min_length=8, max_length=256)
    listings: list[FederationListingInput] = Field(default_factory=list, max_length=25)


class FederationLinkPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["ACTIVE", "NEGOTIATING", "SUSPENDED", "REVOKED"] | None = None
    shared_capabilities: list[CapabilityName] | None = Field(default=None, min_length=1, max_length=4)


class FederationNegotiateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_capabilities: list[CapabilityName] = Field(min_length=1, max_length=4)


def negotiate_capabilities(local_caps: list[str], partner_caps: list[str]) -> list[str]:
    """Compute ordered intersection of supported federation capabilities."""
    local_set = set(local_caps)
    partner_set = set(partner_caps)
    common = [cap for cap in SUPPORTED_CAPABILITIES if cap in local_set and cap in partner_set]
    if not common:
        raise F37DomainError(
            400,
            "R30_F37_NO_COMMON_CAPABILITY",
            "Capability negotiation produced an empty intersection.",
            {"local_capabilities": sorted(local_set), "partner_capabilities": sorted(partner_set)},
        )
    return common


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f37",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize_link(
    link: RjGammaEcosystemFederationLinksF37,
    listings: list[RjGammaFederationListingF37],
) -> dict[str, Any]:
    shared_caps = json.loads(link.shared_capabilities_json)
    return {
        "schema_version": SCHEMA_VERSION,
        "id": link.id,
        "link_id": link.id,
        "tenant_id": link.tenant_id,
        "status": link.status,
        "version": link.version,
        "partner_org_id": link.partner_org_id,
        "shared_capabilities": shared_caps,
        "handshake_ms": round(link.handshake_ms, 3),
        "handshake_sla_ok": link.handshake_ms < HANDSHAKE_SLA_MS,
        "negotiated_token_hash": link.negotiated_token_hash,
        "payload_hash": link.payload_hash,
        "audit_checksum": link.audit_checksum,
        "degraded_fallback_used": link.degraded_fallback_used,
        "listings": [
            {
                "id": item.id,
                "link_id": item.link_id,
                "asset_slug": item.asset_slug,
                "license_tier": item.license_tier,
                "active": item.active,
                "created_at": item.created_at,
            }
            for item in sorted(listings, key=lambda x: x.asset_slug)
        ],
        "cloudevent": build_cloudevent(
            f"evt-{link.id}-v{link.version}",
            link.tenant_id,
            link.id,
            {
                "link_id": link.id,
                "partner_org_id": link.partner_org_id,
                "shared_capabilities": shared_caps,
                "status": link.status,
            },
        ),
        "created_at": link.created_at,
        "updated_at": link.updated_at,
    }


class FederationMarketplaceService:
    async def create_link(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: FederationLinkCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F37_RATE_LIMITER.allow(tenant_id):
            raise F37DomainError(429, "R30_F37_RATE_LIMITED", "Per-tenant federation rate limit exceeded.")

        existing = (
            await session.execute(
                select(RjGammaEcosystemFederationLinksF37).where(
                    RjGammaEcosystemFederationLinksF37.tenant_id == tenant_id,
                    RjGammaEcosystemFederationLinksF37.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            listings = (
                await session.execute(
                    select(RjGammaFederationListingF37).where(
                        RjGammaFederationListingF37.tenant_id == tenant_id,
                        RjGammaFederationListingF37.link_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_link(existing, list(listings)), False

        t0 = time.perf_counter()
        degraded = F37_CIRCUIT_BREAKER.is_open(tenant_id)
        dedup_caps = [cap for cap in SUPPORTED_CAPABILITIES if cap in set(req.requested_capabilities)]
        effective_caps = (
            ["decks:read"] if degraded and "decks:read" in dedup_caps else ([dedup_caps[0]] if degraded else dedup_caps)
        )

        raw_token = req.handshake_token if req.handshake_token is not None else secrets.token_urlsafe(32)
        token_hash = hash_negotiated_token(raw_token)

        safe_payload = {
            "partner_org_id": req.partner_org_id,
            "requested_capabilities": dedup_caps,
            "listings": [item.model_dump() for item in req.listings],
        }
        canonical = json.dumps(safe_payload, sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, "ACTIVE", payload_hash)

        now_iso = datetime.now(UTC).isoformat()
        link_id = f"fed-{uuid.uuid4().hex[:12]}"
        handshake_ms = (time.perf_counter() - t0) * 1000.0

        link = RjGammaEcosystemFederationLinksF37(
            id=link_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status="ACTIVE",
            version=1,
            partner_org_id=req.partner_org_id,
            shared_capabilities_json=json.dumps(effective_caps),
            handshake_ms=handshake_ms,
            negotiated_token_hash=token_hash,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(link)

        orm_listings: list[RjGammaFederationListingF37] = []
        for idx, item in enumerate(req.listings):
            listing = RjGammaFederationListingF37(
                id=f"lst-{link_id}-{idx}-{uuid.uuid4().hex[:6]}",
                link_id=link_id,
                tenant_id=tenant_id,
                asset_slug=item.asset_slug,
                license_tier=item.license_tier,
                active=item.active,
                created_at=now_iso,
            )
            session.add(listing)
            orm_listings.append(listing)

        await session.commit()
        return _serialize_link(link, orm_listings), True

    async def list_links(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        links = (
            await session.execute(
                select(RjGammaEcosystemFederationLinksF37).where(
                    RjGammaEcosystemFederationLinksF37.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        if not links:
            return []
        listings = (
            await session.execute(
                select(RjGammaFederationListingF37).where(RjGammaFederationListingF37.tenant_id == tenant_id)
            )
        ).scalars().all()
        by_link: dict[str, list[RjGammaFederationListingF37]] = defaultdict(list)
        for item in listings:
            by_link[item.link_id].append(item)
        return [_serialize_link(link, by_link.get(link.id, [])) for link in links]

    async def get_link(self, session: AsyncSession, *, tenant_id: str, link_id: str) -> dict[str, Any]:
        link = (
            await session.execute(
                select(RjGammaEcosystemFederationLinksF37).where(
                    RjGammaEcosystemFederationLinksF37.id == link_id,
                    RjGammaEcosystemFederationLinksF37.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if link is None:
            raise F37DomainError(404, "R30_F37_NOT_FOUND", f"Federation link '{link_id}' not found.")
        listings = (
            await session.execute(
                select(RjGammaFederationListingF37).where(
                    RjGammaFederationListingF37.tenant_id == tenant_id,
                    RjGammaFederationListingF37.link_id == link_id,
                )
            )
        ).scalars().all()
        return _serialize_link(link, list(listings))

    async def patch_link(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        link_id: str,
        req: FederationLinkPatchRequest,
    ) -> dict[str, Any]:
        link = (
            await session.execute(
                select(RjGammaEcosystemFederationLinksF37).where(
                    RjGammaEcosystemFederationLinksF37.id == link_id,
                    RjGammaEcosystemFederationLinksF37.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if link is None:
            raise F37DomainError(404, "R30_F37_NOT_FOUND", f"Federation link '{link_id}' not found.")
        if link.version != req.expected_version:
            raise F37DomainError(
                409,
                "R30_F37_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {link.version}.",
            )
        if req.status is not None:
            link.status = req.status
        if req.shared_capabilities is not None:
            ordered = [cap for cap in SUPPORTED_CAPABILITIES if cap in set(req.shared_capabilities)]
            link.shared_capabilities_json = json.dumps(ordered)
        link.version += 1
        link.updated_at = datetime.now(UTC).isoformat()
        link.audit_checksum = compute_hmac_checksum(tenant_id, link.idempotency_key, link.status, link.payload_hash)
        session.add(link)
        await session.commit()
        return await self.get_link(session, tenant_id=tenant_id, link_id=link_id)

    async def negotiate_link(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        link_id: str,
        req: FederationNegotiateRequest,
    ) -> dict[str, Any]:
        if not F37_RATE_LIMITER.allow(tenant_id):
            raise F37DomainError(429, "R30_F37_RATE_LIMITED", "Per-tenant federation rate limit exceeded.")

        link = (
            await session.execute(
                select(RjGammaEcosystemFederationLinksF37).where(
                    RjGammaEcosystemFederationLinksF37.id == link_id,
                    RjGammaEcosystemFederationLinksF37.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if link is None:
            raise F37DomainError(404, "R30_F37_NOT_FOUND", f"Federation link '{link_id}' not found.")

        t0 = time.perf_counter()
        local_caps = json.loads(link.shared_capabilities_json)
        try:
            common_caps = negotiate_capabilities(local_caps, list(req.partner_capabilities))
        except F37DomainError:
            F37_CIRCUIT_BREAKER.record_failure(tenant_id)
            raise

        handshake_ms = (time.perf_counter() - t0) * 1000.0
        link.shared_capabilities_json = json.dumps(common_caps)
        link.handshake_ms = handshake_ms
        link.negotiated_token_hash = hash_negotiated_token(secrets.token_urlsafe(32))
        link.degraded_fallback_used = F37_CIRCUIT_BREAKER.is_open(tenant_id)
        link.version += 1
        link.updated_at = datetime.now(UTC).isoformat()
        link.audit_checksum = compute_hmac_checksum(tenant_id, link.idempotency_key, link.status, link.payload_hash)
        session.add(link)
        await session.commit()
        return await self.get_link(session, tenant_id=tenant_id, link_id=link_id)

    async def delete_link(self, session: AsyncSession, *, tenant_id: str, link_id: str) -> dict[str, Any]:
        link = (
            await session.execute(
                select(RjGammaEcosystemFederationLinksF37).where(
                    RjGammaEcosystemFederationLinksF37.id == link_id,
                    RjGammaEcosystemFederationLinksF37.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if link is None:
            raise F37DomainError(404, "R30_F37_NOT_FOUND", f"Federation link '{link_id}' not found.")
        await session.execute(
            delete(RjGammaFederationListingF37).where(
                RjGammaFederationListingF37.tenant_id == tenant_id,
                RjGammaFederationListingF37.link_id == link_id,
            )
        )
        await session.delete(link)
        await session.commit()
        return {"deleted": True, "link_id": link_id, "schema_version": SCHEMA_VERSION}
