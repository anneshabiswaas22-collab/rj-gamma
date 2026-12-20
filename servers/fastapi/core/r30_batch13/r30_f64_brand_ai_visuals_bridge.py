"""Core production service for R30-F64 (Brand-Consistent AI Visuals Bridge R17)."""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from models.sql.r30_f64_brand_ai_visuals_bridge import (
    BrandVisualJobF64,
    C2paVisualAssetF64,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.brand_consistent_ai_visuals_bridge.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f64"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f64-signing-secret"
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "16:9": (1280, 720),
    "4:3": (1024, 768),
    "1:1": (1024, 1024),
    "9:16": (720, 1280),
}


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F64_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Missing production signing secret for R30-F64",
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode("utf-8")


def validate_palette_hex(palette: list[str]) -> list[str]:
    """Validate that palette is non-empty and every entry matches ^#[0-9A-Fa-f]{6}$."""
    if not palette:
        raise HTTPException(
            status_code=400,
            detail="Brand palette must contain at least one hex color",
        )
    normalized: list[str] = []
    for color in palette:
        candidate = color.strip()
        if not HEX_COLOR_RE.match(candidate):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid hex color '{color}': expected format #RRGGBB",
            )
        normalized.append(candidate.upper())
    return normalized


def compute_provenance_hmac(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    manifest_sha256: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{manifest_sha256}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_provenance_hmac(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    manifest_sha256: str,
    expected: str,
) -> bool:
    computed = compute_provenance_hmac(tenant_id, idempotency_key, status, manifest_sha256)
    return hmac.compare_digest(computed, expected)


def compute_c2pa_manifest_sha256(
    *,
    tenant_id: str,
    deck_id: str,
    slide_index: int,
    brand_kit_id: str,
    palette_hex: list[str],
    style_lora_ref: str,
    art_director_prompt: str,
    aspect_ratio: str,
) -> str:
    canonical = json.dumps(
        {
            "c2pa_version": "2.1",
            "generator": EVENT_SOURCE,
            "tenant_id": tenant_id,
            "deck_id": deck_id,
            "slide_index": slide_index,
            "brand_kit_id": brand_kit_id,
            "palette_hex": palette_hex,
            "style_lora_ref": style_lora_ref,
            "art_director_prompt": art_director_prompt,
            "aspect_ratio": aspect_ratio,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def synthesize_brand_svg(
    *,
    palette_hex: list[str],
    aspect_ratio: str,
    brand_kit_id: str,
    art_director_prompt: str,
    manifest_sha256: str,
) -> str:
    """Synthesize a deterministic brand-palette SVG placeholder with C2PA metadata."""
    width, height = ASPECT_DIMENSIONS.get(aspect_ratio, (1280, 720))
    primary = palette_hex[0]
    secondary = palette_hex[1] if len(palette_hex) > 1 else primary
    accent = palette_hex[2] if len(palette_hex) > 2 else secondary
    safe_brand = html.escape(brand_kit_id, quote=True)
    safe_prompt = html.escape(art_director_prompt[:120], quote=True)
    safe_manifest = html.escape(manifest_sha256[:16], quote=True)
    swatches = "".join(
        f'<rect x="{40 + idx * 52}" y="{height - 76}" width="40" height="40" rx="6" fill="{c}" />'
        for idx, c in enumerate(palette_hex[:8])
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" data-brand-kit="{safe_brand}" '
        f'data-c2pa-sha256="{safe_manifest}">'
        f"<defs>"
        f'<linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">'
        f'<stop offset="0%" stop-color="{primary}" />'
        f'<stop offset="100%" stop-color="{secondary}" />'
        f"</linearGradient>"
        f"</defs>"
        f'<rect width="{width}" height="{height}" fill="url(#bg)" />'
        f'<circle cx="{width - 180}" cy="160" r="110" fill="{accent}" fill-opacity="0.35" />'
        f'<text x="40" y="72" font-family="sans-serif" font-size="28" fill="#FFFFFF">'
        f"{safe_brand} ({aspect_ratio})</text>"
        f'<text x="40" y="114" font-family="sans-serif" font-size="18" fill="#FFFFFF" opacity="0.9">'
        f"{safe_prompt}</text>"
        f"{swatches}"
        f"</svg>"
    )


def compute_palette_compliance_score(palette_hex: list[str], svg_content: str) -> float:
    """Compute fraction of declared brand palette colors applied in the SVG output."""
    if not palette_hex:
        return 0.0
    upper_svg = svg_content.upper()
    hits = sum(1 for c in palette_hex[:8] if c.upper() in upper_svg)
    denominator = min(len(palette_hex), 8)
    return round(hits / denominator, 4)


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
            raise HTTPException(
                status_code=503,
                detail="R30-F64 circuit breaker open for tenant",
            )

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
            raise HTTPException(status_code=429, detail="R30-F64 rate limit exceeded")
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
        raise HTTPException(
            status_code=400,
            detail="Cyclic visual composition dependency DAG detected",
        )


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


class CreateBrandVisualJobRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    slide_index: int = Field(default=1, ge=1, le=500)
    brand_kit_id: str = Field(min_length=1, max_length=64)
    palette_hex: list[str] = Field(min_length=1, max_length=16)
    style_lora_ref: str = Field(default="lora://brand-default/v1", max_length=256)
    art_director_prompt: str = Field(min_length=4, max_length=4000)
    aspect_ratio: Literal["16:9", "4:3", "1:1", "9:16"] = "16:9"
    asset_formats: list[Literal["svg", "png", "webp"]] = Field(
        default_factory=lambda: ["svg", "png"]
    )
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateBrandVisualJobRequest(BaseModel):
    expected_version: int = Field(ge=1)
    palette_hex: list[str] | None = Field(default=None, min_length=1, max_length=16)
    art_director_prompt: str | None = Field(default=None, min_length=4, max_length=4000)
    status: Literal["synthesized", "approved", "archived"] | None = None


class BrandAiVisualsBridgeService:
    """Async SQLModel service for R30-F64 Brand-Consistent AI Visuals Bridge R17."""

    @staticmethod
    def _serialize_asset(asset: C2paVisualAssetF64) -> dict[str, Any]:
        return {
            "id": asset.id,
            "visual_job_id": asset.visual_job_id,
            "tenant_id": asset.tenant_id,
            "asset_format": asset.asset_format,
            "c2pa_manifest_sha256": asset.c2pa_manifest_sha256,
            "palette_compliance_score": asset.palette_compliance_score,
            "preview_svg": asset.preview_svg,
            "created_at": asset.created_at,
        }

    @classmethod
    def _serialize(
        cls,
        row: BrandVisualJobF64,
        assets: list[C2paVisualAssetF64] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        palette_hex = json.loads(row.palette_hex_json) if row.palette_hex_json else []
        dependency_graph = (
            json.loads(row.dependency_graph_json)
            if row.dependency_graph_json
            else {"nodes": [], "edges": []}
        )
        manifest_sha256 = compute_c2pa_manifest_sha256(
            tenant_id=row.tenant_id,
            deck_id=row.deck_id,
            slide_index=row.slide_index,
            brand_kit_id=row.brand_kit_id,
            palette_hex=palette_hex,
            style_lora_ref=row.style_lora_ref,
            art_director_prompt=row.art_director_prompt,
            aspect_ratio=row.aspect_ratio,
        )
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "deck_id": row.deck_id,
            "slide_index": row.slide_index,
            "brand_kit_id": row.brand_kit_id,
            "palette_hex": palette_hex,
            "style_lora_ref": row.style_lora_ref,
            "art_director_prompt": row.art_director_prompt,
            "aspect_ratio": row.aspect_ratio,
            "dependency_graph": dependency_graph,
            "c2pa_manifest_sha256": manifest_sha256,
            "provenance_hmac": row.provenance_hmac,
            "hmac_valid": verify_provenance_hmac(
                row.tenant_id,
                row.idempotency_key,
                row.status,
                manifest_sha256,
                row.provenance_hmac,
            ),
            "status": row.status,
            "version": row.version,
            "idempotency_key": row.idempotency_key,
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if assets is not None:
            payload["assets"] = [cls._serialize_asset(a) for a in assets]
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
        req: CreateBrandVisualJobRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        palette_hex = validate_palette_hex(req.palette_hex)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(BrandVisualJobF64).where(
                    BrandVisualJobF64.tenant_id == tenant_id,
                    BrandVisualJobF64.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing_assets = (
                await session.execute(
                    select(C2paVisualAssetF64).where(
                        C2paVisualAssetF64.tenant_id == tenant_id,
                        C2paVisualAssetF64.visual_job_id == existing.id,
                    )
                )
            ).scalars().all()
            return cls._serialize(existing, assets=list(existing_assets)), False

        manifest_sha256 = compute_c2pa_manifest_sha256(
            tenant_id=tenant_id,
            deck_id=req.deck_id,
            slide_index=req.slide_index,
            brand_kit_id=req.brand_kit_id,
            palette_hex=palette_hex,
            style_lora_ref=req.style_lora_ref,
            art_director_prompt=req.art_director_prompt,
            aspect_ratio=req.aspect_ratio,
        )
        status = "synthesized"
        provenance_hmac = compute_provenance_hmac(
            tenant_id, idempotency_key, status, manifest_sha256
        )
        preview_svg = synthesize_brand_svg(
            palette_hex=palette_hex,
            aspect_ratio=req.aspect_ratio,
            brand_kit_id=req.brand_kit_id,
            art_director_prompt=req.art_director_prompt,
            manifest_sha256=manifest_sha256,
        )
        compliance_score = compute_palette_compliance_score(palette_hex, preview_svg)
        now_iso = datetime.now(UTC).isoformat()
        job_id = f"bvj-{uuid.uuid4().hex[:12]}"
        dep_graph = {
            "nodes": req.dependency_nodes,
            "edges": [list(e) for e in req.dependency_edges],
        }

        row = BrandVisualJobF64(
            id=job_id,
            tenant_id=tenant_id,
            deck_id=req.deck_id,
            slide_index=req.slide_index,
            brand_kit_id=req.brand_kit_id,
            palette_hex_json=json.dumps(palette_hex),
            style_lora_ref=req.style_lora_ref,
            art_director_prompt=req.art_director_prompt,
            aspect_ratio=req.aspect_ratio,
            dependency_graph_json=json.dumps(dep_graph),
            provenance_hmac=provenance_hmac,
            status=status,
            version=1,
            idempotency_key=idempotency_key,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        formats = list(dict.fromkeys(req.asset_formats)) or ["svg"]
        created_assets: list[C2paVisualAssetF64] = []
        for fmt in formats:
            asset_sha = hashlib.sha256(f"{fmt}|{manifest_sha256}".encode()).hexdigest()
            asset = C2paVisualAssetF64(
                id=f"c2p-{uuid.uuid4().hex[:12]}",
                visual_job_id=job_id,
                tenant_id=tenant_id,
                asset_format=fmt,
                c2pa_manifest_sha256=asset_sha,
                palette_compliance_score=compliance_score,
                preview_svg=preview_svg if fmt == "svg" else "",
                created_at=now_iso,
            )
            session.add(asset)
            created_assets.append(asset)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=job_id,
            data={
                "id": job_id,
                "brand_kit_id": row.brand_kit_id,
                "aspect_ratio": row.aspect_ratio,
                "c2pa_manifest_sha256": manifest_sha256,
                "palette_compliance_score": compliance_score,
            },
        )
        return cls._serialize(row, assets=created_assets, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(BrandVisualJobF64).where(BrandVisualJobF64.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(BrandVisualJobF64).where(
                    BrandVisualJobF64.tenant_id == tenant_id,
                    BrandVisualJobF64.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand visual job not found")
        assets = (
            await session.execute(
                select(C2paVisualAssetF64).where(
                    C2paVisualAssetF64.tenant_id == tenant_id,
                    C2paVisualAssetF64.visual_job_id == item_id,
                )
            )
        ).scalars().all()
        return cls._serialize(row, assets=list(assets))

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateBrandVisualJobRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(BrandVisualJobF64).where(
                    BrandVisualJobF64.tenant_id == tenant_id,
                    BrandVisualJobF64.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand visual job not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock conflict: expected version "
                    f"{req.expected_version}, got {row.version}"
                ),
            )
        if req.palette_hex is not None:
            validated_palette = validate_palette_hex(req.palette_hex)
            row.palette_hex_json = json.dumps(validated_palette)
        if req.art_director_prompt is not None:
            row.art_director_prompt = req.art_director_prompt
        if req.status is not None:
            row.status = req.status
        palette_hex = json.loads(row.palette_hex_json)
        manifest_sha256 = compute_c2pa_manifest_sha256(
            tenant_id=row.tenant_id,
            deck_id=row.deck_id,
            slide_index=row.slide_index,
            brand_kit_id=row.brand_kit_id,
            palette_hex=palette_hex,
            style_lora_ref=row.style_lora_ref,
            art_director_prompt=row.art_director_prompt,
            aspect_ratio=row.aspect_ratio,
        )
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        row.provenance_hmac = compute_provenance_hmac(
            tenant_id, row.idempotency_key, row.status, manifest_sha256
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        event = build_cloudevent(
            subject=row.id,
            data={"id": row.id, "version": row.version, "status": row.status},
        )
        return cls._serialize(row, event=event)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(BrandVisualJobF64).where(
                    BrandVisualJobF64.tenant_id == tenant_id,
                    BrandVisualJobF64.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand visual job not found")
        await session.execute(
            delete(C2paVisualAssetF64).where(
                C2paVisualAssetF64.tenant_id == tenant_id,
                C2paVisualAssetF64.visual_job_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_assets": True}
