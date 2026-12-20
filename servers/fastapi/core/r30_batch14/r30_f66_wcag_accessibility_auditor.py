"""Core production service for R30-F66 (WCAG 2.2 AA Slide Accessibility Auditor)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from models.sql.r30_f66_wcag_accessibility_auditor import (
    WcagAuditF66,
    WcagFindingF66,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.wcag_2_2_aa_slide_accessibility_auditor.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f66"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f66-signing-secret"
WCAG_AA_CONTRAST_THRESHOLD = 4.5
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

CriterionKind = Literal["1.4.3_contrast", "1.1.1_alt_text", "1.3.2_reading_order"]
SeverityKind = Literal["critical", "warning", "pass"]
AuditStatus = Literal["audited", "remediated", "archived"]


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F66_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F66")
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


def normalize_hex_color(value: str, label: str) -> str:
    cleaned = value.strip()
    if not HEX_COLOR_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {label} hex color '{value}'; expected #RRGGBB",
        )
    return cleaned.upper()


def _relative_luminance(hex_color: str) -> float:
    r = int(hex_color[1:3], 16) / 255.0
    g = int(hex_color[3:5], 16) / 255.0
    b = int(hex_color[5:7], 16) / 255.0

    def _linearize(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    return 0.2126 * _linearize(r) + 0.7152 * _linearize(g) + 0.0722 * _linearize(b)


def compute_wcag_contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Compute WCAG 2.2 contrast ratio from #RRGGBB foreground and background colors."""
    fg_norm = normalize_hex_color(fg_hex, "fg_hex")
    bg_norm = normalize_hex_color(bg_hex, "bg_hex")
    lum_fg = _relative_luminance(fg_norm)
    lum_bg = _relative_luminance(bg_norm)
    lighter = max(lum_fg, lum_bg)
    darker = min(lum_fg, lum_bg)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _generate_findings(
    *,
    deck_id: str,
    slide_index: int,
    fg_hex: str,
    bg_hex: str,
    contrast_ratio: float,
    missing_alt_count: int,
    reading_order_valid: bool,
) -> list[tuple[CriterionKind, SeverityKind, str]]:
    findings: list[tuple[CriterionKind, SeverityKind, str]] = []

    if contrast_ratio >= WCAG_AA_CONTRAST_THRESHOLD:
        findings.append(
            (
                "1.4.3_contrast",
                "pass",
                f"Contrast ratio {contrast_ratio:.2f}:1 ({fg_hex} on {bg_hex}) meets WCAG 2.2 AA (>= 4.5:1).",
            )
        )
    else:
        severity: SeverityKind = "critical" if contrast_ratio < 3.0 else "warning"
        findings.append(
            (
                "1.4.3_contrast",
                severity,
                (
                    f"Contrast ratio {contrast_ratio:.2f}:1 ({fg_hex} on {bg_hex}) is below 4.5:1. "
                    "Use #111827 on #FFFFFF (17.74:1) or #FFFFFF on #111827 for AA compliance."
                ),
            )
        )

    if missing_alt_count == 0:
        findings.append(
            (
                "1.1.1_alt_text",
                "pass",
                f"All visual elements on {deck_id} slide {slide_index} include descriptive alt text.",
            )
        )
    else:
        findings.append(
            (
                "1.1.1_alt_text",
                "critical",
                (
                    f"Detected {missing_alt_count} visual(s) missing alt text on {deck_id} slide {slide_index}. "
                    f"Suggested alt template: 'Visual summary for slide {slide_index} of {deck_id}; "
                    "describe key metric, trend, and takeaway.'"
                ),
            )
        )

    if reading_order_valid:
        findings.append(
            (
                "1.3.2_reading_order",
                "pass",
                f"DOM/tab reading order on {deck_id} slide {slide_index} is acyclic and PDF/UA-2 compatible.",
            )
        )
    else:
        findings.append(
            (
                "1.3.2_reading_order",
                "warning",
                (
                    f"Reading order on {deck_id} slide {slide_index} is invalid. "
                    "Sequence heading -> subtitle -> body -> chart caption -> footer before PDF/UA-2 export."
                ),
            )
        )

    return findings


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
            raise HTTPException(status_code=503, detail="R30-F66 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F66 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic slide reading-order dependency DAG detected")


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


class CreateWcagAuditRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    slide_index: int = Field(default=0, ge=0, le=1000)
    fg_hex: str = Field(min_length=1, max_length=16)
    bg_hex: str = Field(min_length=1, max_length=16)
    missing_alt_count: int = Field(default=0, ge=0, le=500)
    reading_order_valid: bool = True
    reading_order_nodes: list[str] = Field(default_factory=list)
    reading_order_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateWcagAuditRequest(BaseModel):
    expected_version: int = Field(ge=1)
    fg_hex: str | None = Field(default=None, min_length=1, max_length=16)
    bg_hex: str | None = Field(default=None, min_length=1, max_length=16)
    missing_alt_count: int | None = Field(default=None, ge=0, le=500)
    reading_order_valid: bool | None = None
    status: AuditStatus | None = None


class WcagAccessibilityAuditorService:
    """Async SQLModel service for R30-F66 WCAG 2.2 AA Slide Accessibility Auditor."""

    @staticmethod
    def _serialize(
        row: WcagAuditF66,
        findings: list[WcagFindingF66] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "slide_index": row.slide_index,
            "fg_hex": row.fg_hex,
            "bg_hex": row.bg_hex,
            "contrast_ratio": row.contrast_ratio,
            "wcag_aa_passed": row.wcag_aa_passed,
            "missing_alt_count": row.missing_alt_count,
            "reading_order_valid": row.reading_order_valid,
            "pdf_ua2_ready": row.pdf_ua2_ready,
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
        if findings is not None:
            payload["findings"] = [
                {
                    "id": f.id,
                    "audit_id": f.audit_id,
                    "criterion": f.criterion,
                    "severity": f.severity,
                    "auto_fix_suggestion": f.auto_fix_suggestion,
                    "created_at": f.created_at,
                }
                for f in findings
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
        req: CreateWcagAuditRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        fg_norm = normalize_hex_color(req.fg_hex, "fg_hex")
        bg_norm = normalize_hex_color(req.bg_hex, "bg_hex")
        if req.reading_order_nodes or req.reading_order_edges:
            validate_dag_acyclic(req.reading_order_nodes, req.reading_order_edges)

        existing = (
            await session.execute(
                select(WcagAuditF66).where(
                    WcagAuditF66.tenant_id == tenant_id,
                    WcagAuditF66.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            findings = list(
                (
                    await session.execute(
                        select(WcagFindingF66).where(
                            WcagFindingF66.tenant_id == tenant_id,
                            WcagFindingF66.audit_id == existing.id,
                        )
                    )
                ).scalars().all()
            )
            return cls._serialize(existing, findings=findings), False

        contrast_ratio = compute_wcag_contrast_ratio(fg_norm, bg_norm)
        wcag_aa_passed = contrast_ratio >= WCAG_AA_CONTRAST_THRESHOLD
        pdf_ua2_ready = wcag_aa_passed and req.missing_alt_count == 0 and req.reading_order_valid
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "slide_index": req.slide_index,
                "fg_hex": fg_norm,
                "bg_hex": bg_norm,
                "contrast_ratio": contrast_ratio,
                "missing_alt_count": req.missing_alt_count,
                "reading_order_valid": req.reading_order_valid,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "audited"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        audit_id = f"wcag-{uuid.uuid4().hex[:12]}"

        row = WcagAuditF66(
            id=audit_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            slide_index=req.slide_index,
            fg_hex=fg_norm,
            bg_hex=bg_norm,
            contrast_ratio=contrast_ratio,
            wcag_aa_passed=wcag_aa_passed,
            missing_alt_count=req.missing_alt_count,
            reading_order_valid=req.reading_order_valid,
            pdf_ua2_ready=pdf_ua2_ready,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        finding_rows: list[WcagFindingF66] = []
        for criterion, severity, suggestion in _generate_findings(
            deck_id=req.deck_id,
            slide_index=req.slide_index,
            fg_hex=fg_norm,
            bg_hex=bg_norm,
            contrast_ratio=contrast_ratio,
            missing_alt_count=req.missing_alt_count,
            reading_order_valid=req.reading_order_valid,
        ):
            f_row = WcagFindingF66(
                id=f"fnd-{uuid.uuid4().hex[:12]}",
                audit_id=audit_id,
                tenant_id=tenant_id,
                criterion=criterion,
                severity=severity,
                auto_fix_suggestion=suggestion,
                created_at=now_iso,
            )
            session.add(f_row)
            finding_rows.append(f_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=audit_id,
            data={
                "tenant_id": tenant_id,
                "deck_id": req.deck_id,
                "slide_index": req.slide_index,
                "contrast_ratio": contrast_ratio,
                "wcag_aa_passed": wcag_aa_passed,
                "pdf_ua2_ready": pdf_ua2_ready,
            },
        )
        return cls._serialize(row, findings=finding_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(WcagAuditF66)
                    .where(WcagAuditF66.tenant_id == tenant_id)
                    .order_by(WcagAuditF66.created_at.desc())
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
                select(WcagAuditF66).where(
                    WcagAuditF66.tenant_id == tenant_id,
                    WcagAuditF66.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="WCAG audit not found")
        findings = list(
            (
                await session.execute(
                    select(WcagFindingF66).where(
                        WcagFindingF66.tenant_id == tenant_id,
                        WcagFindingF66.audit_id == row.id,
                    )
                )
            ).scalars().all()
        )
        return cls._serialize(row, findings=findings)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateWcagAuditRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(WcagAuditF66).where(
                    WcagAuditF66.tenant_id == tenant_id,
                    WcagAuditF66.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="WCAG audit not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )

        if req.fg_hex is not None:
            row.fg_hex = normalize_hex_color(req.fg_hex, "fg_hex")
        if req.bg_hex is not None:
            row.bg_hex = normalize_hex_color(req.bg_hex, "bg_hex")
        if req.missing_alt_count is not None:
            row.missing_alt_count = req.missing_alt_count
        if req.reading_order_valid is not None:
            row.reading_order_valid = req.reading_order_valid
        if req.status is not None:
            row.status = req.status

        row.contrast_ratio = compute_wcag_contrast_ratio(row.fg_hex, row.bg_hex)
        row.wcag_aa_passed = row.contrast_ratio >= WCAG_AA_CONTRAST_THRESHOLD
        row.pdf_ua2_ready = row.wcag_aa_passed and row.missing_alt_count == 0 and row.reading_order_valid

        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "slide_index": row.slide_index,
                "fg_hex": row.fg_hex,
                "bg_hex": row.bg_hex,
                "contrast_ratio": row.contrast_ratio,
                "missing_alt_count": row.missing_alt_count,
                "reading_order_valid": row.reading_order_valid,
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.audit_checksum = compute_hmac_checksum(
            row.tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        row.version += 1
        now_iso = datetime.now(UTC).isoformat()
        row.updated_at = now_iso

        await session.execute(
            delete(WcagFindingF66).where(
                WcagFindingF66.tenant_id == tenant_id,
                WcagFindingF66.audit_id == row.id,
            )
        )
        finding_rows: list[WcagFindingF66] = []
        for criterion, severity, suggestion in _generate_findings(
            deck_id=row.deck_id,
            slide_index=row.slide_index,
            fg_hex=row.fg_hex,
            bg_hex=row.bg_hex,
            contrast_ratio=row.contrast_ratio,
            missing_alt_count=row.missing_alt_count,
            reading_order_valid=row.reading_order_valid,
        ):
            f_row = WcagFindingF66(
                id=f"fnd-{uuid.uuid4().hex[:12]}",
                audit_id=row.id,
                tenant_id=tenant_id,
                criterion=criterion,
                severity=severity,
                auto_fix_suggestion=suggestion,
                created_at=now_iso,
            )
            session.add(f_row)
            finding_rows.append(f_row)

        await session.commit()
        await session.refresh(row)
        return cls._serialize(row, findings=finding_rows)

    @classmethod
    async def delete_item(cls, session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(WcagAuditF66).where(
                    WcagAuditF66.tenant_id == tenant_id,
                    WcagAuditF66.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="WCAG audit not found")
        await session.execute(
            delete(WcagFindingF66).where(
                WcagFindingF66.tenant_id == tenant_id,
                WcagFindingF66.audit_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
