"""Core production service for R30-F79 (Open-Weight AI Model Research & Commercial-Safe Routing)."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import HTTPException
from models.sql.r30_f79_open_weight_model_routing import (
    ModelLicenseAuditF79,
    OpenWeightRouteF79,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.open_weight_model_routing.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f79"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f79-signing-secret"

COMMERCIAL_SAFE_SPDX_ALLOWLIST: frozenset[str] = frozenset(
    {
        "Apache-2.0",
        "MIT",
        "BSD-3-Clause",
        "Llama-3-Community-Commercial",
    }
)

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.goog",
    }
)


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F79_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F79")
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_policy_sha256(
    route_name: str,
    model_id: str,
    license_spdx: str,
    endpoint_url: str,
    max_vram_gb: float,
    cost_per_1m_tokens_usd: float,
    status: str,
) -> str:
    canonical = json.dumps(
        {
            "route_name": route_name,
            "model_id": model_id,
            "license_spdx": license_spdx,
            "endpoint_url": endpoint_url,
            "max_vram_gb": max_vram_gb,
            "cost_per_1m_tokens_usd": cost_per_1m_tokens_usd,
            "status": status,
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def compute_hmac_signature(tenant_id: str, idempotency_key: str, status: str, policy_sha256: str) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{policy_sha256}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_signature(
    tenant_id: str, idempotency_key: str, status: str, policy_sha256: str, expected: str
) -> bool:
    computed = compute_hmac_signature(tenant_id, idempotency_key, status, policy_sha256)
    return hmac.compare_digest(computed, expected)


def compute_audit_sha256(tenant_id: str, route_id: str, license_spdx: str, decision: str, created_at: str) -> str:
    msg = f"{tenant_id}|{route_id}|{license_spdx}|{decision}|{created_at}".encode()
    return hashlib.sha256(msg).hexdigest()


def validate_commercial_license(license_spdx: str) -> str:
    """Enforce commercial-safe SPDX allowlist (raises HTTP 400 otherwise)."""
    normalized = license_spdx.strip()
    if normalized not in COMMERCIAL_SAFE_SPDX_ALLOWLIST:
        raise HTTPException(
            status_code=400,
            detail=(
                f"License '{normalized}' is not approved for commercial-safe routing. "
                f"Allowed: {sorted(COMMERCIAL_SAFE_SPDX_ALLOWLIST)}"
            ),
        )
    return normalized


def validate_endpoint_url_ssrf(endpoint_url: str) -> str:
    """Validate endpoint URL is HTTPS and does not target private/loopback/link-local/metadata addresses."""
    raw = endpoint_url.strip()
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise HTTPException(status_code=400, detail="endpoint_url must use https:// with a valid hostname")
    host = parsed.hostname.lower().rstrip(".")
    if host in _BLOCKED_HOSTNAMES or host.endswith((".localhost", ".local")):
        raise HTTPException(status_code=400, detail=f"endpoint_url hostname '{host}' is blocked by SSRF policy")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise HTTPException(status_code=400, detail=f"endpoint_url IP '{host}' is blocked by SSRF policy")
    return raw


def compute_routing_score(max_vram_gb: float, cost_per_1m_tokens_usd: float) -> float:
    """Compute deterministic commercial-safe routing score in (0, 100]."""
    cost_penalty = min(60.0, max(0.0, cost_per_1m_tokens_usd) * 4.0)
    vram_penalty = min(35.0, max(0.0, max_vram_gb) * 0.25)
    return round(max(1.0, 100.0 - cost_penalty - vram_penalty), 2)


class SlidingWindowCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (5 failures within 30 seconds)."""

    def __init__(self, max_failures: int = 5, window_seconds: float = 30.0) -> None:
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        q = self._failures[tenant_id]
        while q and (now - q[0]) > self.window_seconds:
            q.popleft()
        return q

    def check(self, tenant_id: str) -> None:
        if len(self._prune(tenant_id, time.monotonic())) >= self.max_failures:
            raise HTTPException(status_code=503, detail="R30-F79 circuit breaker open for tenant")

    def record_failure(self, tenant_id: str) -> None:
        now = time.monotonic()
        q = self._prune(tenant_id, now)
        q.append(now)

    def record_success(self, tenant_id: str) -> None:
        self._failures[tenant_id].clear()


class AdaptiveTokenBucketLimiter:
    """Per-tenant adaptive token-bucket rate limiter."""

    def __init__(self, capacity: float = 30.0, refill_per_sec: float = 15.0) -> None:
        self.capacity = capacity
        self.refill_per_sec = refill_per_sec
        self._state: dict[str, tuple[float, float]] = {}

    def consume(self, tenant_id: str, cost: float = 1.0) -> None:
        now = time.monotonic()
        tokens, last = self._state.get(tenant_id, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.refill_per_sec)
        if tokens < cost:
            self._state[tenant_id] = (tokens, now)
            raise HTTPException(status_code=429, detail="R30-F79 rate limit exceeded")
        self._state[tenant_id] = (tokens - cost, now)


BREAKER = SlidingWindowCircuitBreaker()
LIMITER = AdaptiveTokenBucketLimiter()


def validate_dag_acyclic(nodes: list[str], edges: list[tuple[str, str]]) -> None:
    """Kahn's topological sort cycle validation (raises HTTP 400 on cycles)."""
    in_degree: dict[str, int] = {n: 0 for n in nodes}
    adj: dict[str, list[str]] = defaultdict(list)
    for src, dst in edges:
        if src not in in_degree:
            in_degree[src] = 0
        if dst not in in_degree:
            in_degree[dst] = 0
        adj[src].append(dst)
        in_degree[dst] += 1
    queue = deque([n for n, d in in_degree.items() if d == 0])
    visited = 0
    while queue:
        u = queue.popleft()
        visited += 1
        for v in adj[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                queue.append(v)
    if visited != len(in_degree):
        raise HTTPException(status_code=400, detail="Cyclic model routing dependency DAG detected")


def build_cloudevent(subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": f"ce-{uuid.uuid4().hex}",
        "source": EVENT_SOURCE,
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


async def sse_event_stream(tenant_id: str) -> AsyncIterator[str]:
    """Yield a CloudEvents 1.0 SSE frame for open-weight model routing status."""
    event = build_cloudevent(
        subject=tenant_id,
        data={"status": "ready", "feature": "R30-F79", "commercial_safe_allowlist": sorted(COMMERCIAL_SAFE_SPDX_ALLOWLIST)},
    )
    yield f"event: open_weight_model_routing\ndata: {json.dumps(event)}\n\n"


class CreateOpenWeightRouteRequest(BaseModel):
    route_name: str = Field(min_length=1, max_length=160)
    model_id: str = Field(min_length=1, max_length=160)
    license_spdx: str = Field(min_length=1, max_length=64)
    endpoint_url: str = Field(min_length=1, max_length=512)
    max_vram_gb: float = Field(gt=0.0, le=2048.0, default=24.0)
    cost_per_1m_tokens_usd: float = Field(ge=0.0, le=1000.0, default=0.5)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateOpenWeightRouteRequest(BaseModel):
    expected_version: int = Field(ge=1)
    status: Literal["active", "quarantined"] | None = None
    endpoint_url: str | None = Field(default=None, min_length=1, max_length=512)
    max_vram_gb: float | None = Field(default=None, gt=0.0, le=2048.0)
    cost_per_1m_tokens_usd: float | None = Field(default=None, ge=0.0, le=1000.0)


class OpenWeightModelRoutingService:
    """Async SQLModel service for R30-F79 Open-Weight AI Model Research & Commercial-Safe Routing."""

    @staticmethod
    def _serialize(
        row: OpenWeightRouteF79,
        audits: list[ModelLicenseAuditF79] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "route_name": row.route_name,
            "model_id": row.model_id,
            "license_spdx": row.license_spdx,
            "endpoint_url": row.endpoint_url,
            "max_vram_gb": row.max_vram_gb,
            "cost_per_1m_tokens_usd": row.cost_per_1m_tokens_usd,
            "commercial_safe": row.commercial_safe,
            "routing_score": row.routing_score,
            "status": row.status,
            "policy_sha256": row.policy_sha256,
            "signature_hmac": row.signature_hmac,
            "signature_valid": verify_hmac_signature(
                row.tenant_id, row.idempotency_key, row.status, row.policy_sha256, row.signature_hmac
            ),
            "idempotency_key": row.idempotency_key,
            "version": row.version,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if audits is not None:
            payload["license_audits"] = [
                {
                    "id": a.id,
                    "route_id": a.route_id,
                    "license_spdx": a.license_spdx,
                    "decision": a.decision,
                    "audit_sha256": a.audit_sha256,
                    "created_at": a.created_at,
                }
                for a in audits
            ]
        if event is not None:
            payload["cloudevent"] = event
        return payload

    @classmethod
    async def create(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: CreateOpenWeightRouteRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        license_spdx = validate_commercial_license(req.license_spdx)
        endpoint_url = validate_endpoint_url_ssrf(req.endpoint_url)

        existing = (
            await session.execute(
                select(OpenWeightRouteF79).where(
                    OpenWeightRouteF79.tenant_id == tenant_id,
                    OpenWeightRouteF79.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            audits = list(
                (
                    await session.execute(
                        select(ModelLicenseAuditF79).where(
                            ModelLicenseAuditF79.tenant_id == tenant_id,
                            ModelLicenseAuditF79.route_id == existing.id,
                        )
                    )
                ).scalars().all()
            )
            return cls._serialize(existing, audits=audits), False

        status = "active"
        routing_score = compute_routing_score(req.max_vram_gb, req.cost_per_1m_tokens_usd)
        policy_sha256 = compute_policy_sha256(
            route_name=req.route_name,
            model_id=req.model_id,
            license_spdx=license_spdx,
            endpoint_url=endpoint_url,
            max_vram_gb=req.max_vram_gb,
            cost_per_1m_tokens_usd=req.cost_per_1m_tokens_usd,
            status=status,
        )
        signature_hmac = compute_hmac_signature(tenant_id, idempotency_key, status, policy_sha256)
        now_iso = datetime.now(UTC).isoformat()
        route_id = f"owr-{uuid.uuid4().hex[:12]}"

        row = OpenWeightRouteF79(
            id=route_id,
            tenant_id=tenant_id,
            route_name=req.route_name,
            model_id=req.model_id,
            license_spdx=license_spdx,
            endpoint_url=endpoint_url,
            max_vram_gb=req.max_vram_gb,
            cost_per_1m_tokens_usd=req.cost_per_1m_tokens_usd,
            commercial_safe=True,
            routing_score=routing_score,
            status=status,
            policy_sha256=policy_sha256,
            signature_hmac=signature_hmac,
            idempotency_key=idempotency_key,
            version=1,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        audit = ModelLicenseAuditF79(
            id=f"mla-{uuid.uuid4().hex[:12]}",
            tenant_id=tenant_id,
            route_id=route_id,
            license_spdx=license_spdx,
            decision="approved",
            audit_sha256=compute_audit_sha256(tenant_id, route_id, license_spdx, "approved", now_iso),
            created_at=now_iso,
        )
        session.add(audit)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)

        event = build_cloudevent(
            subject=route_id,
            data={
                "tenant_id": tenant_id,
                "model_id": req.model_id,
                "license_spdx": license_spdx,
                "routing_score": routing_score,
                "commercial_safe": True,
            },
        )
        return cls._serialize(row, audits=[audit], event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(OpenWeightRouteF79)
                    .where(OpenWeightRouteF79.tenant_id == tenant_id)
                    .order_by(OpenWeightRouteF79.created_at.desc())
                )
            ).scalars().all()
        )
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(OpenWeightRouteF79).where(
                    OpenWeightRouteF79.tenant_id == tenant_id,
                    OpenWeightRouteF79.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Open-weight model route not found")
        audits = list(
            (
                await session.execute(
                    select(ModelLicenseAuditF79).where(
                        ModelLicenseAuditF79.tenant_id == tenant_id,
                        ModelLicenseAuditF79.route_id == row.id,
                    )
                )
            ).scalars().all()
        )
        return cls._serialize(row, audits=audits)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateOpenWeightRouteRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(OpenWeightRouteF79).where(
                    OpenWeightRouteF79.tenant_id == tenant_id,
                    OpenWeightRouteF79.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Open-weight model route not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )
        if req.endpoint_url is not None:
            row.endpoint_url = validate_endpoint_url_ssrf(req.endpoint_url)
        if req.max_vram_gb is not None:
            row.max_vram_gb = req.max_vram_gb
        if req.cost_per_1m_tokens_usd is not None:
            row.cost_per_1m_tokens_usd = req.cost_per_1m_tokens_usd
        if req.status is not None:
            row.status = req.status

        row.routing_score = compute_routing_score(row.max_vram_gb, row.cost_per_1m_tokens_usd)
        row.policy_sha256 = compute_policy_sha256(
            route_name=row.route_name,
            model_id=row.model_id,
            license_spdx=row.license_spdx,
            endpoint_url=row.endpoint_url,
            max_vram_gb=row.max_vram_gb,
            cost_per_1m_tokens_usd=row.cost_per_1m_tokens_usd,
            status=row.status,
        )
        row.signature_hmac = compute_hmac_signature(
            row.tenant_id, row.idempotency_key, row.status, row.policy_sha256
        )
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        await session.commit()
        await session.refresh(row)
        return cls._serialize(row)

    @classmethod
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(OpenWeightRouteF79).where(
                    OpenWeightRouteF79.tenant_id == tenant_id,
                    OpenWeightRouteF79.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Open-weight model route not found")
        await session.execute(
            delete(ModelLicenseAuditF79).where(
                ModelLicenseAuditF79.tenant_id == tenant_id,
                ModelLicenseAuditF79.route_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
