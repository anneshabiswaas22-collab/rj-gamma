"""Core production service for R30-F74 (1-Click Co-Brand & Dark/Light Restyler)."""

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
from models.sql.r30_f74_cobrand_theme_restyler import (
    CobrandRestyleF74,
    SemanticTokenSwapF74,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.one_click_co_brand_dark_light_restyler.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f74"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f74-signing-secret"
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F74_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F74")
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
            raise HTTPException(status_code=503, detail="R30-F74 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F74 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic semantic token dependency DAG detected")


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


def _validate_public_logo_url(url: str | None) -> None:
    if not url:
        return
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="Invalid prospect logo URL")
    host = parsed.hostname.lower()
    if host in ("localhost", "0.0.0.0") or host.endswith((".local", ".internal")):
        raise HTTPException(status_code=400, detail="Private or loopback logo URLs are blocked")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(status_code=400, detail="Private or link-local IP addresses are blocked")
    except ValueError:
        pass


def _validate_accent_hex(accent_hex: str) -> str:
    if not HEX_COLOR_RE.match(accent_hex):
        raise HTTPException(status_code=400, detail=f"Invalid prospect accent hex color: {accent_hex}")
    return accent_hex.upper()


def _enforce_master_lock(master_lock_respected: bool) -> None:
    if not master_lock_respected:
        raise HTTPException(
            status_code=400,
            detail="Master brand lock must be respected during co-brand restyling",
        )


def _generate_semantic_token_swaps(
    theme_mode: Literal["light", "dark"],
    prospect_accent_hex: str,
    prospect_logo_url: str | None,
) -> list[tuple[str, str, str, bool]]:
    """Build deterministic semantic token swaps: (token_name, previous_value, swapped_value, locked_preserved)."""
    accent = prospect_accent_hex.upper()
    if theme_mode == "dark":
        palette = [
            ("color.surface.canvas", "#FFFFFF", "#0B1120", False),
            ("color.surface.elevated", "#F8FAFC", "#111827", False),
            ("color.ink.primary", "#0F172A", "#F8FAFC", False),
            ("color.ink.muted", "#475569", "#94A3B8", False),
            ("color.border.subtle", "#E2E8F0", "#1E293B", False),
        ]
    else:
        palette = [
            ("color.surface.canvas", "#0B1120", "#FFFFFF", False),
            ("color.surface.elevated", "#111827", "#F8FAFC", False),
            ("color.ink.primary", "#F8FAFC", "#0F172A", False),
            ("color.ink.muted", "#94A3B8", "#475569", False),
            ("color.border.subtle", "#1E293B", "#E2E8F0", False),
        ]

    swaps: list[tuple[str, str, str, bool]] = [
        *palette,
        ("color.accent.cobrand", "#2563EB", accent, False),
        ("brand.master.lock_mark", "locked-master-v1", "locked-master-v1", True),
        ("brand.master.legal_footer", "locked-legal-v1", "locked-legal-v1", True),
    ]
    if prospect_logo_url:
        swaps.append(("brand.cobrand.logo_url", "none", prospect_logo_url, False))
    return swaps


class CreateCobrandRestyleRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=128)
    prospect_name: str = Field(min_length=1, max_length=160)
    theme_mode: Literal["light", "dark"] = "light"
    prospect_accent_hex: str = Field(min_length=7, max_length=7)
    prospect_logo_url: str | None = Field(default=None, max_length=512)
    master_lock_respected: bool = True
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateCobrandRestyleRequest(BaseModel):
    expected_version: int = Field(ge=1)
    theme_mode: Literal["light", "dark"] | None = None
    prospect_accent_hex: str | None = Field(default=None, min_length=7, max_length=7)
    prospect_logo_url: str | None = Field(default=None, max_length=512)
    master_lock_respected: bool | None = None
    status: Literal["applied", "preview", "archived"] | None = None


class CobrandThemeRestylerService:
    """Async SQLModel service for R30-F74 1-Click Co-Brand & Dark/Light Restyler."""

    @staticmethod
    def _serialize(
        row: CobrandRestyleF74,
        swaps: list[SemanticTokenSwapF74] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "prospect_name": row.prospect_name,
            "theme_mode": row.theme_mode,
            "prospect_accent_hex": row.prospect_accent_hex,
            "prospect_logo_url": row.prospect_logo_url,
            "master_lock_respected": row.master_lock_respected,
            "swap_count": row.swap_count,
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
        if swaps is not None:
            payload["swaps"] = [
                {
                    "id": s.id,
                    "restyle_id": s.restyle_id,
                    "token_name": s.token_name,
                    "previous_value": s.previous_value,
                    "swapped_value": s.swapped_value,
                    "locked_preserved": s.locked_preserved,
                    "created_at": s.created_at,
                }
                for s in swaps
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
        req: CreateCobrandRestyleRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        _enforce_master_lock(req.master_lock_respected)
        norm_accent = _validate_accent_hex(req.prospect_accent_hex)
        _validate_public_logo_url(req.prospect_logo_url)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(CobrandRestyleF74).where(
                    CobrandRestyleF74.tenant_id == tenant_id,
                    CobrandRestyleF74.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            swaps = list(
                (
                    await session.execute(
                        select(SemanticTokenSwapF74).where(
                            SemanticTokenSwapF74.tenant_id == tenant_id,
                            SemanticTokenSwapF74.restyle_id == existing.id,
                        )
                    )
                ).scalars().all()
            )
            return cls._serialize(existing, swaps=swaps), False

        swap_specs = _generate_semantic_token_swaps(
            req.theme_mode, norm_accent, req.prospect_logo_url
        )
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "prospect_name": req.prospect_name,
                "theme_mode": req.theme_mode,
                "prospect_accent_hex": norm_accent,
                "prospect_logo_url": req.prospect_logo_url,
                "master_lock_respected": req.master_lock_respected,
                "swaps": [
                    {"token": t, "prev": p, "next": n, "locked": lp}
                    for t, p, n, lp in swap_specs
                ],
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "applied"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        restyle_id = f"cbr-{uuid.uuid4().hex[:12]}"

        row = CobrandRestyleF74(
            id=restyle_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            prospect_name=req.prospect_name,
            theme_mode=req.theme_mode,
            prospect_accent_hex=norm_accent,
            prospect_logo_url=req.prospect_logo_url,
            master_lock_respected=req.master_lock_respected,
            swap_count=len(swap_specs),
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        swap_rows: list[SemanticTokenSwapF74] = []
        for token_name, prev_val, swapped_val, locked in swap_specs:
            s_row = SemanticTokenSwapF74(
                id=f"swp-{uuid.uuid4().hex[:12]}",
                restyle_id=restyle_id,
                tenant_id=tenant_id,
                token_name=token_name,
                previous_value=prev_val,
                swapped_value=swapped_val,
                locked_preserved=locked,
                created_at=now_iso,
            )
            session.add(s_row)
            swap_rows.append(s_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=restyle_id,
            data={
                "tenant_id": tenant_id,
                "deck_id": req.deck_id,
                "theme_mode": req.theme_mode,
                "swap_count": row.swap_count,
            },
        )
        return cls._serialize(row, swaps=swap_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(CobrandRestyleF74)
                    .where(CobrandRestyleF74.tenant_id == tenant_id)
                    .order_by(CobrandRestyleF74.created_at.desc())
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
                select(CobrandRestyleF74).where(
                    CobrandRestyleF74.tenant_id == tenant_id,
                    CobrandRestyleF74.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Co-brand restyle not found")
        swaps = list(
            (
                await session.execute(
                    select(SemanticTokenSwapF74).where(
                        SemanticTokenSwapF74.tenant_id == tenant_id,
                        SemanticTokenSwapF74.restyle_id == row.id,
                    )
                )
            ).scalars().all()
        )
        return cls._serialize(row, swaps=swaps)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateCobrandRestyleRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(CobrandRestyleF74).where(
                    CobrandRestyleF74.tenant_id == tenant_id,
                    CobrandRestyleF74.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Co-brand restyle not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )
        if req.master_lock_respected is not None:
            _enforce_master_lock(req.master_lock_respected)
            row.master_lock_respected = req.master_lock_respected
        if req.theme_mode is not None:
            row.theme_mode = req.theme_mode
        if req.prospect_accent_hex is not None:
            row.prospect_accent_hex = _validate_accent_hex(req.prospect_accent_hex)
        if req.prospect_logo_url is not None:
            _validate_public_logo_url(req.prospect_logo_url)
            row.prospect_logo_url = req.prospect_logo_url or None
        if req.status is not None:
            row.status = req.status

        theme_mode: Literal["light", "dark"] = "dark" if row.theme_mode == "dark" else "light"
        swap_specs = _generate_semantic_token_swaps(
            theme_mode, row.prospect_accent_hex, row.prospect_logo_url
        )
        await session.execute(
            delete(SemanticTokenSwapF74).where(
                SemanticTokenSwapF74.tenant_id == tenant_id,
                SemanticTokenSwapF74.restyle_id == row.id,
            )
        )
        now_iso = datetime.now(UTC).isoformat()
        swap_rows: list[SemanticTokenSwapF74] = []
        for token_name, prev_val, swapped_val, locked in swap_specs:
            s_row = SemanticTokenSwapF74(
                id=f"swp-{uuid.uuid4().hex[:12]}",
                restyle_id=row.id,
                tenant_id=tenant_id,
                token_name=token_name,
                previous_value=prev_val,
                swapped_value=swapped_val,
                locked_preserved=locked,
                created_at=now_iso,
            )
            session.add(s_row)
            swap_rows.append(s_row)

        row.swap_count = len(swap_specs)
        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "prospect_name": row.prospect_name,
                "theme_mode": row.theme_mode,
                "prospect_accent_hex": row.prospect_accent_hex,
                "prospect_logo_url": row.prospect_logo_url,
                "master_lock_respected": row.master_lock_respected,
                "swaps": [
                    {"token": t, "prev": p, "next": n, "locked": lp}
                    for t, p, n, lp in swap_specs
                ],
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.audit_checksum = compute_hmac_checksum(
            row.tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        row.version += 1
        row.updated_at = now_iso
        await session.commit()
        await session.refresh(row)
        return cls._serialize(row, swaps=swap_rows)

    @classmethod
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(CobrandRestyleF74).where(
                    CobrandRestyleF74.tenant_id == tenant_id,
                    CobrandRestyleF74.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Co-brand restyle not found")
        await session.execute(
            delete(SemanticTokenSwapF74).where(
                SemanticTokenSwapF74.tenant_id == tenant_id,
                SemanticTokenSwapF74.restyle_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
