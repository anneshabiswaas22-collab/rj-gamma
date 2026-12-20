"""Layer 2 production domain engine for R30-F10 (R38 Unified AI Router & DLP Guardrails)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f10_ai_router import (
    RjGammaAiDlpUsageLedgerF10,
    RjGammaAiRoutingTraceF10,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "contracts.ai.router.openai.v1"
EVENT_TYPE = "com.atelier.r30.r38_unified_ai_router_dlp_guardrails.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r38-unified-ai-router-dlp-guardrails"

F10_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F10_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(failure_threshold=5, window_seconds=30.0)


@dataclass(frozen=True)
class ModelCandidate:
    model_id: str
    provider: str
    cost_per_1k_usd: float
    p95_latency_ms: int
    quality_score: float
    regions: tuple[str, ...]


MODEL_CATALOG: tuple[ModelCandidate, ...] = (
    ModelCandidate("gemini-2.5-flash", "google", 0.00035, 320, 0.89, ("us", "eu", "apac")),
    ModelCandidate("gpt-4o-mini", "openai", 0.00045, 380, 0.87, ("us", "eu")),
    ModelCandidate("claude-3-5-sonnet", "anthropic", 0.00300, 720, 0.95, ("us", "eu")),
    ModelCandidate("gemini-2.5-pro", "google", 0.00250, 680, 0.96, ("us", "eu", "apac")),
    ModelCandidate("gpt-4o", "openai", 0.00400, 760, 0.94, ("us", "eu")),
    ModelCandidate("local-presenton-fallback-8b", "local", 0.00005, 140, 0.72, ("us", "eu", "apac")),
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_AWS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_API_SECRET_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,})\b")
_CC_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")


class F10DomainError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class AiRouterRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=32000)
    task_profile: Literal["balanced", "low_cost", "low_latency", "max_quality"] = "balanced"
    max_latency_ms: int = Field(default=1500, ge=100, le=30000)
    max_cost_per_1k_usd: float = Field(default=0.01, gt=0.0, le=1.0)
    min_quality_score: float = Field(default=0.75, ge=0.5, le=1.0)
    data_residency: Literal["us", "eu", "apac"] = "us"
    dlp_action: Literal["redact", "block", "audit_only"] = "redact"

    @field_validator("prompt")
    @classmethod
    def _strip_prompt(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("prompt cannot be blank")
        return cleaned


class AiRouterPatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    status: Literal["ROUTED", "COMPLETED", "ESCALATED", "FALLBACK_LOCAL"] | None = None
    override_model: str | None = Field(default=None, min_length=2, max_length=128)
    reviewer_note: str | None = Field(default=None, max_length=500)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(digits[::-1]):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def _pseudonym(category: str, raw_value: str) -> str:
    secret = get_validated_signing_secret()
    digest = hmac.new(secret, f"{category}:{raw_value}".encode(), hashlib.sha256).hexdigest()[:12]
    return f"[REDACTED:{category}:{digest}]"


def scan_and_redact_dlp(text: str, action: str) -> dict[str, Any]:
    findings: list[dict[str, str]] = []
    redacted = text

    def _apply(pattern: re.Pattern[str], category: str, target: str) -> str:
        def _repl(match: re.Match[str]) -> str:
            val = match.group(0)
            token = _pseudonym(category, val)
            findings.append({"category": category, "token": token})
            return token if action == "redact" else val

        return pattern.sub(_repl, target)

    redacted = _apply(_AWS_KEY_RE, "AWS_ACCESS_KEY", redacted)
    redacted = _apply(_API_SECRET_RE, "API_SECRET_TOKEN", redacted)
    redacted = _apply(_SSN_RE, "US_SSN", redacted)
    redacted = _apply(_EMAIL_RE, "EMAIL_ADDRESS", redacted)

    def _cc_repl(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"[^0-9]", "", raw)
        if not _luhn_valid(digits):
            return raw
        token = _pseudonym("PAYMENT_CARD", digits)
        findings.append({"category": "PAYMENT_CARD", "token": token})
        return token if action == "redact" else raw

    redacted = _CC_CANDIDATE_RE.sub(_cc_repl, redacted)
    return {
        "action": action,
        "findings_count": len(findings),
        "categories": sorted({item["category"] for item in findings}),
        "findings": findings,
        "sanitized_prompt": redacted,
    }


def _is_dominated(a: ModelCandidate, b: ModelCandidate) -> bool:
    better_or_equal = (
        b.cost_per_1k_usd <= a.cost_per_1k_usd
        and b.p95_latency_ms <= a.p95_latency_ms
        and b.quality_score >= a.quality_score
    )
    strictly_better = (
        b.cost_per_1k_usd < a.cost_per_1k_usd
        or b.p95_latency_ms < a.p95_latency_ms
        or b.quality_score > a.quality_score
    )
    return better_or_equal and strictly_better


def select_pareto_model(req: AiRouterRequest) -> dict[str, Any]:
    t0 = time.perf_counter()
    eligible = [
        m for m in MODEL_CATALOG
        if m.provider != "local"
        and req.data_residency in m.regions
        and m.p95_latency_ms <= req.max_latency_ms
        and m.cost_per_1k_usd <= req.max_cost_per_1k_usd
        and m.quality_score >= req.min_quality_score
    ]
    if not eligible:
        raise F10DomainError(
            "R30_NO_ELIGIBLE_MODEL",
            "No AI model satisfies the requested cost, latency, quality, and residency bounds.",
            http_status=422,
        )
    frontier = [c for c in eligible if not any(_is_dominated(c, o) for o in eligible if o.model_id != c.model_id)]
    weights = {
        "balanced": (0.35, 0.30, 0.35),
        "low_cost": (0.65, 0.20, 0.15),
        "low_latency": (0.20, 0.65, 0.15),
        "max_quality": (0.15, 0.15, 0.70),
    }[req.task_profile]
    max_c = max(m.cost_per_1k_usd for m in frontier)
    max_l = max(m.p95_latency_ms for m in frontier)

    def _utility(m: ModelCandidate) -> float:
        return round(
            weights[0] * (1.0 - m.cost_per_1k_usd / max(max_c, 1e-9))
            + weights[1] * (1.0 - m.p95_latency_ms / max(max_l, 1))
            + weights[2] * m.quality_score,
            6,
        )

    ranked = sorted(frontier, key=lambda m: (-_utility(m), m.cost_per_1k_usd, m.model_id))
    chosen = ranked[0]
    overhead_ms = round((time.perf_counter() - t0) * 1000.0, 4)
    return {
        "selected_model": chosen.model_id,
        "provider": chosen.provider,
        "cost_per_1k_usd": chosen.cost_per_1k_usd,
        "p95_latency_ms": chosen.p95_latency_ms,
        "quality_score": chosen.quality_score,
        "pareto_frontier": [m.model_id for m in ranked],
        "router_overhead_ms": overhead_ms,
        "sla_within_10ms_p99": overhead_ms < 10.0,
    }


def _compute_audit_checksum(tenant_id: str, trace_id: str, version: int, payload: dict[str, Any]) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {"tenant_id": tenant_id, "trace_id": trace_id, "version": version, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaAiRoutingTraceF10) -> bool:
    expected = _compute_audit_checksum(row.tenant_id, row.id, row.version, json.loads(row.payload_json))
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: AiRouterRequest) -> str:
    canonical = json.dumps(req.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


class UnifiedAiRouterDlpService:
    def __init__(self) -> None:
        self._degraded_tenants: set[str] = set()

    def set_degraded_mode(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def _is_degraded(self, tenant_id: str, force_degraded: bool) -> bool:
        return force_degraded or tenant_id in self._degraded_tenants or F10_CIRCUIT_BREAKER.is_open(tenant_id)

    def _serialize(self, row: RjGammaAiRoutingTraceF10) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "resource_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "selected_model": row.selected_model,
            "dlp_findings_count": row.dlp_findings_count,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            **payload,
        }

    async def route_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: AiRouterRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        req_hash = _request_hash(req)
        existing = (
            await session.execute(
                select(RjGammaAiRoutingTraceF10).where(
                    RjGammaAiRoutingTraceF10.tenant_id == tenant_id,
                    RjGammaAiRoutingTraceF10.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F10DomainError("R30_IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with different payload.", 409)
            return self._serialize(existing), False

        dlp = scan_and_redact_dlp(req.prompt, req.dlp_action)
        if req.dlp_action == "block" and dlp["findings_count"] > 0:
            raise F10DomainError(
                "R30_DLP_POLICY_BLOCKED",
                "Prompt blocked by DLP policy due to detected PII or credentials.",
                http_status=422,
                details={"findings_count": dlp["findings_count"], "categories": dlp["categories"]},
            )

        if self._is_degraded(tenant_id, force_degraded):
            t0 = time.perf_counter()
            fb = MODEL_CATALOG[-1]
            routing = {
                "selected_model": fb.model_id,
                "provider": fb.provider,
                "cost_per_1k_usd": fb.cost_per_1k_usd,
                "p95_latency_ms": fb.p95_latency_ms,
                "quality_score": fb.quality_score,
                "pareto_frontier": [fb.model_id],
                "router_overhead_ms": round((time.perf_counter() - t0) * 1000.0, 4),
                "sla_within_10ms_p99": True,
                "degraded_fallback": True,
            }
            status = "FALLBACK_LOCAL"
        else:
            routing = select_pareto_model(req)
            routing["degraded_fallback"] = False
            status = "ROUTED"

        prompt_tokens = max(1, (len(dlp["sanitized_prompt"]) + 3) // 4)
        estimated_cost = round((prompt_tokens / 1000.0) * float(routing["cost_per_1k_usd"]), 8)
        trace_id = f"f10_{uuid.uuid4().hex[:16]}"
        now = _utc_now()
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=trace_id,
            tenant_id=tenant_id,
            data={"selected_model": routing["selected_model"], "dlp_findings_count": dlp["findings_count"], "status": status},
        )
        payload = {
            "routing": routing,
            "dlp": {
                "action": dlp["action"],
                "findings_count": dlp["findings_count"],
                "categories": dlp["categories"],
                "sanitized_prompt_preview": dlp["sanitized_prompt"][:240],
            },
            "usage": {"prompt_tokens": prompt_tokens, "estimated_cost_usd": estimated_cost},
            "cloudevent": cloudevent,
            "reviewer_note": None,
        }
        row = RjGammaAiRoutingTraceF10(
            id=trace_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=status,
            version=1,
            selected_model=str(routing["selected_model"]),
            dlp_findings_count=int(dlp["findings_count"]),
            is_deleted=False,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(tenant_id, trace_id, 1, payload),
            created_at=now,
            updated_at=now,
        )
        ledger = RjGammaAiDlpUsageLedgerF10(
            id=f"f10_led_{uuid.uuid4().hex[:14]}",
            tenant_id=tenant_id,
            trace_id=trace_id,
            selected_model=str(routing["selected_model"]),
            prompt_tokens=prompt_tokens,
            estimated_cost_usd=estimated_cost,
            router_overhead_ms=float(routing["router_overhead_ms"]),
            created_at=now,
        )
        session.add(row)
        session.add(ledger)
        await session.commit()
        return self._serialize(row), True

    async def get_trace(self, *, session: AsyncSession, tenant_id: str, trace_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaAiRoutingTraceF10).where(
                    RjGammaAiRoutingTraceF10.id == trace_id,
                    RjGammaAiRoutingTraceF10.tenant_id == tenant_id,
                    RjGammaAiRoutingTraceF10.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F10DomainError("R30_NOT_FOUND", "Routing trace not found.", http_status=404)
        return self._serialize(row)

    async def patch_trace(self, *, session: AsyncSession, tenant_id: str, trace_id: str, req: AiRouterPatchRequest) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaAiRoutingTraceF10).where(
                    RjGammaAiRoutingTraceF10.id == trace_id,
                    RjGammaAiRoutingTraceF10.tenant_id == tenant_id,
                    RjGammaAiRoutingTraceF10.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F10DomainError("R30_NOT_FOUND", "Routing trace not found.", http_status=404)
        if row.version != req.expected_version:
            raise F10DomainError("R30_VERSION_CONFLICT", f"Expected version {req.expected_version}, found {row.version}.", 409)
        payload = json.loads(row.payload_json)
        if req.status is not None:
            row.status = req.status
        if req.override_model is not None:
            row.selected_model = req.override_model
            payload["routing"]["selected_model"] = req.override_model
        if req.reviewer_note is not None:
            payload["reviewer_note"] = req.reviewer_note
        row.version += 1
        row.updated_at = _utc_now()
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(row.tenant_id, row.id, row.version, payload)
        await session.commit()
        return self._serialize(row)

    async def delete_trace_preserving_usage(self, *, session: AsyncSession, tenant_id: str, trace_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaAiRoutingTraceF10).where(
                    RjGammaAiRoutingTraceF10.id == trace_id,
                    RjGammaAiRoutingTraceF10.tenant_id == tenant_id,
                    RjGammaAiRoutingTraceF10.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F10DomainError("R30_NOT_FOUND", "Routing trace not found.", http_status=404)
        row.is_deleted = True
        row.status = "DELETED"
        row.version += 1
        row.updated_at = _utc_now()
        row.audit_checksum = _compute_audit_checksum(row.tenant_id, row.id, row.version, json.loads(row.payload_json))
        await session.commit()
        return {"schema_version": SCHEMA_VERSION, "resource_id": trace_id, "tenant_id": tenant_id, "deleted": True, "usage_ledger_preserved": True}

    async def get_tenant_usage(self, *, session: AsyncSession, tenant_id: str) -> dict[str, Any]:
        total_requests, total_tokens, total_cost, max_overhead = (
            await session.execute(
                select(
                    func.count(RjGammaAiDlpUsageLedgerF10.id),
                    func.coalesce(func.sum(RjGammaAiDlpUsageLedgerF10.prompt_tokens), 0),
                    func.coalesce(func.sum(RjGammaAiDlpUsageLedgerF10.estimated_cost_usd), 0.0),
                    func.coalesce(func.max(RjGammaAiDlpUsageLedgerF10.router_overhead_ms), 0.0),
                ).where(RjGammaAiDlpUsageLedgerF10.tenant_id == tenant_id)
            )
        ).one()
        return {
            "schema_version": SCHEMA_VERSION,
            "tenant_id": tenant_id,
            "total_routed_requests": int(total_requests or 0),
            "total_prompt_tokens": int(total_tokens or 0),
            "total_estimated_cost_usd": round(float(total_cost or 0.0), 8),
            "max_router_overhead_ms": round(float(max_overhead or 0.0), 4),
            "immutable_ledger": True,
        }
