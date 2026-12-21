"""Layer 2 production domain logic for R30-F01 (Brand-Locked Slide Theme & Master Kit)."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal
from urllib.parse import urlsplit

from core.r30_batch1.r30_runtime_controls import get_validated_signing_secret
from models.sql.r30_f01_brand_locked import (
    RjGammaCoreF01Checkpoint,
    RjGammaCoreF01State,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlmodel import SQLModel

SCHEMA_VERSION: Literal["internal.core.v1"] = "internal.core.v1"
EVENT_TYPE: Literal["com.atelier.r30.brand_locked_slide_theme_master_kit.v1"] = (
    "com.atelier.r30.brand_locked_slide_theme_master_kit.v1"
)
GENESIS_CHECKSUM = "0" * 64
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_FORBIDDEN_HOSTS = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal", "metadata"})


class StateStatus(str, Enum):
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    COMPILED = "COMPILED"
    LOCKED = "LOCKED"
    FAILED = "FAILED"
    DEGRADED_FALLBACK = "DEGRADED_FALLBACK"


class F01DomainError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


def _seal_secret() -> bytes:
    return get_validated_signing_secret("RJ_GAMMA_F01_SEAL_SECRET", "RJ_GAMMA_SIGNING_SECRET", "AUTH_SECRET_KEY")


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_hmac_audit_checksum(
    *,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload: dict[str, Any],
) -> str:
    msg = f"{previous_checksum}|{tenant_id}|{idempotency_key}|{status}|{_canonical_json(payload)}".encode()
    return hmac.new(_seal_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_audit_checksum(
    *,
    expected_checksum: str,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload: dict[str, Any],
) -> bool:
    computed = compute_hmac_audit_checksum(
        previous_checksum=previous_checksum,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        status=status,
        payload=payload,
    )
    return hmac.compare_digest(computed, expected_checksum)


def validate_ssrf_safe_url(url: str) -> str:
    if not url or any(ord(c) < 0x20 or c.isspace() for c in url):
        raise ValueError("R30_SSRF_BLOCKED: invalid URL characters")
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("R30_SSRF_BLOCKED: only http/https schemes permitted")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ValueError("R30_SSRF_BLOCKED: userinfo not allowed")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host in _FORBIDDEN_HOSTS or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError(f"R30_SSRF_BLOCKED: forbidden host '{host}'")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified:
            raise ValueError(f"R30_SSRF_BLOCKED: forbidden IP '{ip}'")
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped and (
            ip.ipv4_mapped.is_private or ip.ipv4_mapped.is_loopback or ip.ipv4_mapped.is_link_local
        ):
            raise ValueError(f"R30_SSRF_BLOCKED: forbidden IPv4-mapped IP '{ip}'")
    except ValueError as exc:
        if "R30_SSRF_BLOCKED" in str(exc):
            raise
    return url


def _wcag_contrast(fg_hex: str, bg_hex: str) -> float:
    def _lum(h: str) -> float:
        r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (1, 3, 5))
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    l1, l2 = _lum(fg_hex), _lum(bg_hex)
    return round((max(l1, l2) + 0.05) / (min(l1, l2) + 0.05), 3)


class BrandColorToken(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    hex_value: str
    role: Literal["primary", "secondary", "background", "surface", "text_primary", "text_secondary", "accent", "danger"]
    locked: bool = True

    @field_validator("hex_value")
    @classmethod
    def _check_hex(cls, v: str) -> str:
        if not _HEX_RE.match(v):
            raise ValueError("hex_value must match #RRGGBB")
        return v.upper()


class AssetPlacementRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=64)
    asset_url: str
    zone: Literal["top_left", "top_right", "bottom_left", "bottom_right", "header", "footer"]
    locked: bool = True

    @field_validator("asset_url")
    @classmethod
    def _check_url(cls, v: str) -> str:
        return validate_ssrf_safe_url(v)


class DeckASTNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str = Field(min_length=1, max_length=64)
    node_type: Literal["deck", "slide", "text", "media", "chart"]
    children: list[str] = Field(default_factory=list)
    color_token: str | None = None
    background_token: str | None = None


class BrandLockedKitSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kit_name: str = Field(min_length=1, max_length=128)
    brand_id: str = Field(min_length=1, max_length=64)
    palette: list[BrandColorToken] = Field(min_length=2, max_length=32)
    heading_font: str = Field(min_length=1, max_length=64)
    body_font: str = Field(min_length=1, max_length=64)
    wcag_level: Literal["AA", "AAA"] = "AA"
    assets: list[AssetPlacementRule] = Field(default_factory=list, max_length=16)
    deck_ast: list[DeckASTNode] = Field(default_factory=list, max_length=512)


class BrandLockedCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spec: BrandLockedKitSpec
    target_status: Literal["DRAFT", "VALIDATED", "COMPILED", "LOCKED"] = "COMPILED"
    correlation_id: str | None = None


class BrandLockedUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    target_status: StateStatus
    reason: str | None = Field(default=None, max_length=256)


def validate_ast_dag_kahn(nodes: list[DeckASTNode]) -> dict[str, int]:
    """Kahn's topological sort verifying bounded DAG with zero cycles."""
    if not nodes:
        return {"node_count": 0, "edge_count": 0}
    node_map = {n.node_id: n for n in nodes}
    if len(node_map) != len(nodes):
        raise F01DomainError("R30_DUPLICATE_NODE", "Duplicate DeckAST node_id detected.", 400)
    in_degree: dict[str, int] = {nid: 0 for nid in node_map}
    edge_count = 0
    for n in nodes:
        for child_id in n.children:
            if child_id not in node_map:
                raise F01DomainError("R30_DANGLING_CHILD", f"Unknown child node '{child_id}'.", 400)
            in_degree[child_id] += 1
            edge_count += 1
    queue = deque(nid for nid, deg in in_degree.items() if deg == 0)
    visited = 0
    while queue:
        cur = queue.popleft()
        visited += 1
        for nxt in node_map[cur].children:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)
    if visited != len(nodes):
        raise F01DomainError("R30_AST_CYCLE_DETECTED", "Cyclic DeckAST graph is forbidden.", 400)
    return {"node_count": len(nodes), "edge_count": edge_count}


def validate_wcag_palette(spec: BrandLockedKitSpec) -> list[dict[str, Any]]:
    required = 7.0 if spec.wcag_level == "AAA" else 4.5
    bgs = [t for t in spec.palette if t.role in {"background", "surface"}]
    fgs = [t for t in spec.palette if t.role in {"text_primary", "primary", "accent"}]
    if not bgs or not fgs:
        bgs, fgs = [spec.palette[0]], [spec.palette[1]]
    results = []
    for fg in fgs:
        for bg in bgs:
            ratio = _wcag_contrast(fg.hex_value, bg.hex_value)
            passed = ratio >= required
            results.append(
                {
                    "foreground_token": fg.name,
                    "background_token": bg.name,
                    "contrast_ratio": ratio,
                    "required_ratio": required,
                    "passed": passed,
                }
            )
            if not passed:
                raise F01DomainError(
                    "R30_WCAG_VIOLATION",
                    f"Contrast {fg.name}/{bg.name} ({ratio}:1) fails WCAG {spec.wcag_level} ({required}:1).",
                    422,
                    {"results": results},
                )
    return results


class BrandLockedProductionService:
    """Per-tenant isolated R30-F01 service with SQLModel persistence and HMAC audit chain."""

    def __init__(self) -> None:
        # Per-tenant degraded mode set (NEVER a global boolean singleton)
        self._degraded_tenants: set[str] = set()

    def set_tenant_degraded(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def is_tenant_degraded(self, tenant_id: str) -> bool:
        return tenant_id in self._degraded_tenants

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: BrandLockedCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        spec_dict = req.spec.model_dump(mode="json")
        payload_hash = hashlib.sha256(_canonical_json(spec_dict).encode()).hexdigest()

        lookup = select(RjGammaCoreF01State).where(
            RjGammaCoreF01State.tenant_id == tenant_id,
            RjGammaCoreF01State.idempotency_key == idempotency_key,
        )

        def replay(row: RjGammaCoreF01State) -> tuple[dict[str, Any], bool]:
            if not hmac.compare_digest(row.payload_hash, payload_hash):
                raise F01DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with a conflicting payload hash.",
                    409,
                )
            return self._serialize(row, latency_ms=(time.perf_counter() - started) * 1000.0), False

        existing = (await session.execute(lookup)).scalar_one_or_none()
        if existing is not None:
            return replay(existing)

        ast_metrics = validate_ast_dag_kahn(req.spec.deck_ast)
        wcag_results = validate_wcag_palette(req.spec)

        degraded = force_degraded or self.is_tenant_degraded(tenant_id)
        final_status = StateStatus.DEGRADED_FALLBACK.value if degraded else req.target_status
        now = datetime.now(UTC).isoformat()
        resource_id = f"f01_{uuid.uuid4().hex[:16]}"
        css_vars = {f"--brand-{t.name}": t.hex_value for t in req.spec.palette}
        payload_doc = {
            "spec": spec_dict,
            "manifest": {
                "css_variables": css_vars,
                "wcag_results": wcag_results,
                "ast_metrics": ast_metrics,
                "degraded_fallback_used": degraded,
            },
        }
        checksum = compute_hmac_audit_checksum(
            previous_checksum=GENESIS_CHECKSUM,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=final_status,
            payload=payload_doc,
        )
        row = RjGammaCoreF01State(
            id=resource_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=final_status,
            version=1,
            payload_hash=payload_hash,
            payload_json=_canonical_json(payload_doc),
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now,
            updated_at=now,
        )
        ckpt = RjGammaCoreF01Checkpoint(
            id=f"ckpt_{uuid.uuid4().hex[:16]}",
            resource_id=resource_id,
            tenant_id=tenant_id,
            step_index=1,
            status=final_status,
            previous_checksum=GENESIS_CHECKSUM,
            checksum=checksum,
            timestamp=now,
        )
        result = self._serialize(row, latency_ms=(time.perf_counter() - started) * 1000.0)
        session.add(row)
        session.add(ckpt)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            winner = (await session.execute(lookup)).scalar_one_or_none()
            if winner is None:
                raise
            return replay(winner)
        return result, True

    async def get_kit(self, *, session: AsyncSession, tenant_id: str, kit_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        row = (
            await session.execute(
                select(RjGammaCoreF01State).where(
                    RjGammaCoreF01State.id == kit_id,
                    RjGammaCoreF01State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F01DomainError("R30_NOT_FOUND", f"Brand kit '{kit_id}' not found.", 404)
        return self._serialize(row, latency_ms=(time.perf_counter() - started) * 1000.0)

    async def list_kits(self, *, session: AsyncSession, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaCoreF01State)
                .where(RjGammaCoreF01State.tenant_id == tenant_id)
                .order_by(RjGammaCoreF01State.created_at.desc())
            )
        ).scalars().all()
        return [self._serialize(r, latency_ms=0.0) for r in rows]

    async def transition_kit(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        kit_id: str,
        req: BrandLockedUpdateRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = (
            await session.execute(
                select(RjGammaCoreF01State).where(
                    RjGammaCoreF01State.id == kit_id,
                    RjGammaCoreF01State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F01DomainError("R30_NOT_FOUND", f"Brand kit '{kit_id}' not found.", 404)
        if row.version != req.expected_version:
            raise F01DomainError(
                "R30_VERSION_CONFLICT",
                f"Optimistic lock conflict: expected version {req.expected_version}, current is {row.version}.",
                409,
            )
        payload_doc = json.loads(row.payload_json)
        new_checksum = compute_hmac_audit_checksum(
            previous_checksum=row.audit_checksum,
            tenant_id=tenant_id,
            idempotency_key=row.idempotency_key,
            status=req.target_status.value,
            payload=payload_doc,
        )
        now = datetime.now(UTC).isoformat()
        ckpt = RjGammaCoreF01Checkpoint(
            id=f"ckpt_{uuid.uuid4().hex[:16]}",
            resource_id=row.id,
            tenant_id=tenant_id,
            step_index=row.version + 1,
            status=req.target_status.value,
            previous_checksum=row.audit_checksum,
            checksum=new_checksum,
            timestamp=now,
        )
        updated = await session.execute(
            update(RjGammaCoreF01State)
            .where(
                RjGammaCoreF01State.id == kit_id,
                RjGammaCoreF01State.tenant_id == tenant_id,
                RjGammaCoreF01State.version == req.expected_version,
            )
            .values(
                status=req.target_status.value,
                version=req.expected_version + 1,
                audit_checksum=new_checksum,
                updated_at=now,
            )
        )
        if updated.rowcount != 1:
            await session.rollback()
            raise F01DomainError(
                "R30_VERSION_CONFLICT",
                "The kit changed while applying this transition. Reload before retrying.",
                409,
            )
        await session.refresh(row)
        result = self._serialize(row, latency_ms=(time.perf_counter() - started) * 1000.0)
        session.add(ckpt)
        await session.commit()
        return result

    async def delete_kit_cascading(self, *, session: AsyncSession, tenant_id: str, kit_id: str) -> dict[str, Any]:
        # Acquire the write on the same state row as transition_kit before removing its checkpoints.
        deleted = await session.execute(
            delete(RjGammaCoreF01State).where(
                RjGammaCoreF01State.id == kit_id,
                RjGammaCoreF01State.tenant_id == tenant_id,
            )
        )
        if deleted.rowcount != 1:
            await session.rollback()
            raise F01DomainError("R30_NOT_FOUND", f"Brand kit '{kit_id}' not found.", 404)
        await session.execute(
            delete(RjGammaCoreF01Checkpoint).where(
                RjGammaCoreF01Checkpoint.resource_id == kit_id,
                RjGammaCoreF01Checkpoint.tenant_id == tenant_id,
            )
        )
        await session.commit()
        return {"deleted": True, "resource_id": kit_id, "tenant_id": tenant_id}

    async def get_checkpoints(self, *, session: AsyncSession, tenant_id: str, kit_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaCoreF01Checkpoint)
                .where(
                    RjGammaCoreF01Checkpoint.resource_id == kit_id,
                    RjGammaCoreF01Checkpoint.tenant_id == tenant_id,
                )
                .order_by(RjGammaCoreF01Checkpoint.step_index.asc())
            )
        ).scalars().all()
        return [
            {
                "event_type": EVENT_TYPE,
                "schema_version": SCHEMA_VERSION,
                "event_id": r.id,
                "resource_id": r.resource_id,
                "tenant_id": r.tenant_id,
                "sequence": r.step_index,
                "status": r.status,
                "previous_checksum": r.previous_checksum,
                "audit_checksum": r.checksum,
                "timestamp_utc": r.timestamp,
            }
            for r in rows
        ]

    @staticmethod
    def _serialize(row: RjGammaCoreF01State, *, latency_ms: float) -> dict[str, Any]:
        payload_doc = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "feature_id": "R30-F01",
            "resource_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "audit_checksum": row.audit_checksum,
            "degraded_fallback_used": row.degraded_fallback_used,
            "server_latency_ms": round(latency_ms, 3),
            "spec": payload_doc["spec"],
            "manifest": payload_doc["manifest"],
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }


async def ensure_f01_tables(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
