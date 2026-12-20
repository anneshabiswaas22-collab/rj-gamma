"""Core production service for R30-F70 (Brand-Kit Auto-Extractor: URL/PDF/Figma)."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import HTTPException
from models.sql.r30_f70_brand_kit_extractor import (
    BrandKitExtractionF70,
    DtcgDesignTokenF70,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.brand_kit_auto_extractor.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f70"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f70-signing-secret"
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F70_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F70")
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_hmac_checksum(tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    tenant_id: str, idempotency_key: str, status: str, payload_hash: str, expected: str
) -> bool:
    computed = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
    return hmac.compare_digest(computed, expected)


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
            raise HTTPException(status_code=503, detail="R30-F70 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F70 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic brand token dependency DAG detected")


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


def _validate_public_locator(source_kind: str, locator: str) -> None:
    if source_kind != "url":
        return
    parsed = urlparse(locator)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="Invalid brand source URL")
    host = parsed.hostname.lower()
    if host in ("localhost", "0.0.0.0") or host.endswith((".local", ".internal")):
        raise HTTPException(status_code=400, detail="Private or loopback URLs are blocked for brand extraction")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(status_code=400, detail="Private or link-local IP addresses are blocked")
    except ValueError:
        pass


class CreateBrandKitExtractionRequest(BaseModel):
    brand_name: str = Field(min_length=1, max_length=160)
    source_kind: Literal["url", "pdf", "figma"] = "url"
    source_locator: str = Field(min_length=3, max_length=512)
    extracted_colors: list[str] = Field(min_length=1, max_length=16)
    primary_font_family: str = Field(default="Inter", min_length=1, max_length=128)
    secondary_font_family: str = Field(default="Source Serif 4", min_length=1, max_length=128)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateBrandKitExtractionRequest(BaseModel):
    expected_version: int = Field(ge=1)
    primary_font_family: str | None = Field(default=None, min_length=1, max_length=128)
    secondary_font_family: str | None = Field(default=None, min_length=1, max_length=128)
    status: Literal["extracted", "approved", "archived"] | None = None


def _build_dtcg_bundle(
    colors: list[str], primary_font: str, secondary_font: str
) -> tuple[dict[str, Any], list[tuple[str, str, str]]]:
    color_roles = ["primary", "secondary", "accent", "surface", "ink", "muted"]
    color_tokens: dict[str, Any] = {}
    flat_tokens: list[tuple[str, str, str]] = []
    for idx, hex_val in enumerate(colors):
        role = color_roles[idx] if idx < len(color_roles) else f"palette_{idx + 1}"
        norm = hex_val.upper()
        color_tokens[role] = {"$type": "color", "$value": norm}
        flat_tokens.append((f"color.{role}", "color", norm))
    typography_tokens = {
        "heading": {"$type": "fontFamily", "$value": primary_font},
        "body": {"$type": "fontFamily", "$value": secondary_font},
    }
    flat_tokens.append(("typography.heading", "fontFamily", primary_font))
    flat_tokens.append(("typography.body", "fontFamily", secondary_font))
    bundle = {
        "$schema": "https://design-tokens.github.io/community-group/format/",
        "color": color_tokens,
        "typography": typography_tokens,
    }
    return bundle, flat_tokens


class BrandKitExtractorService:
    """Async SQLModel service for R30-F70 Brand-Kit Auto-Extractor (URL/PDF/Figma)."""

    @staticmethod
    def _serialize(
        row: BrandKitExtractionF70,
        tokens: list[DtcgDesignTokenF70] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "brand_name": row.brand_name,
            "source_kind": row.source_kind,
            "source_locator": row.source_locator,
            "primary_font_family": row.primary_font_family,
            "secondary_font_family": row.secondary_font_family,
            "dtcg_bundle": json.loads(row.dtcg_bundle_json),
            "token_count": row.token_count,
            "status": row.status,
            "version": row.version,
            "payload_hash": row.payload_hash,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_hmac_checksum(
                row.tenant_id, row.idempotency_key, row.status, row.payload_hash, row.audit_checksum
            ),
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if tokens is not None:
            payload["tokens"] = [
                {
                    "id": t.id,
                    "token_path": t.token_path,
                    "token_type": t.token_type,
                    "token_value": t.token_value,
                    "created_at": t.created_at,
                }
                for t in tokens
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
        actor_id: str,
        idempotency_key: str,
        req: CreateBrandKitExtractionRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        _validate_public_locator(req.source_kind, req.source_locator)
        for color in req.extracted_colors:
            if not HEX_COLOR_RE.match(color):
                raise HTTPException(status_code=400, detail=f"Invalid hex color token: {color}")
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(BrandKitExtractionF70).where(
                    BrandKitExtractionF70.tenant_id == tenant_id,
                    BrandKitExtractionF70.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            tokens = list(
                (
                    await session.execute(
                        select(DtcgDesignTokenF70).where(
                            DtcgDesignTokenF70.tenant_id == tenant_id,
                            DtcgDesignTokenF70.extraction_id == existing.id,
                        )
                    )
                ).scalars().all()
            )
            return cls._serialize(existing, tokens=tokens), False

        dtcg_bundle, flat_tokens = _build_dtcg_bundle(
            req.extracted_colors, req.primary_font_family, req.secondary_font_family
        )
        bundle_json = json.dumps(dtcg_bundle, sort_keys=True)
        canonical = json.dumps(
            {
                "brand_name": req.brand_name,
                "source_kind": req.source_kind,
                "source_locator": req.source_locator,
                "dtcg_bundle": dtcg_bundle,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "extracted"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        ext_id = f"bkt-{uuid.uuid4().hex[:12]}"

        row = BrandKitExtractionF70(
            id=ext_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            brand_name=req.brand_name,
            source_kind=req.source_kind,
            source_locator=req.source_locator,
            primary_font_family=req.primary_font_family,
            secondary_font_family=req.secondary_font_family,
            dtcg_bundle_json=bundle_json,
            token_count=len(flat_tokens),
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        token_rows: list[DtcgDesignTokenF70] = []
        for path, t_type, val in flat_tokens:
            t_row = DtcgDesignTokenF70(
                id=f"dtg-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                extraction_id=ext_id,
                token_path=path,
                token_type=t_type,
                token_value=val,
                created_at=now_iso,
            )
            session.add(t_row)
            token_rows.append(t_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=ext_id,
            data={"tenant_id": tenant_id, "source_kind": req.source_kind, "token_count": row.token_count},
        )
        return cls._serialize(row, tokens=token_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(BrandKitExtractionF70)
                    .where(BrandKitExtractionF70.tenant_id == tenant_id)
                    .order_by(BrandKitExtractionF70.created_at.desc())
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
                select(BrandKitExtractionF70).where(
                    BrandKitExtractionF70.tenant_id == tenant_id,
                    BrandKitExtractionF70.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand kit extraction not found")
        tokens = list(
            (
                await session.execute(
                    select(DtcgDesignTokenF70).where(
                        DtcgDesignTokenF70.tenant_id == tenant_id,
                        DtcgDesignTokenF70.extraction_id == row.id,
                    )
                )
            ).scalars().all()
        )
        return cls._serialize(row, tokens=tokens)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateBrandKitExtractionRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(BrandKitExtractionF70).where(
                    BrandKitExtractionF70.tenant_id == tenant_id,
                    BrandKitExtractionF70.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand kit extraction not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )
        if req.primary_font_family is not None:
            row.primary_font_family = req.primary_font_family
        if req.secondary_font_family is not None:
            row.secondary_font_family = req.secondary_font_family
        if req.status is not None:
            row.status = req.status

        bundle = json.loads(row.dtcg_bundle_json)
        bundle["typography"]["heading"]["$value"] = row.primary_font_family
        bundle["typography"]["body"]["$value"] = row.secondary_font_family
        row.dtcg_bundle_json = json.dumps(bundle, sort_keys=True)
        canonical = json.dumps(
            {
                "brand_name": row.brand_name,
                "source_kind": row.source_kind,
                "source_locator": row.source_locator,
                "dtcg_bundle": bundle,
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.audit_checksum = compute_hmac_checksum(
            row.tenant_id, row.idempotency_key, row.status, row.payload_hash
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
                select(BrandKitExtractionF70).where(
                    BrandKitExtractionF70.tenant_id == tenant_id,
                    BrandKitExtractionF70.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand kit extraction not found")
        await session.execute(
            delete(DtcgDesignTokenF70).where(
                DtcgDesignTokenF70.tenant_id == tenant_id,
                DtcgDesignTokenF70.extraction_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
