"""Layer 2 production domain engine for R30-F11 (R07 Telemetry, Error & Usage Metering Hook)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f11_telemetry import (
    RjGammaTelemetrySloWindowF11,
    RjGammaTelemetrySpanF11,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "contracts.telemetry.otel.v1"
EVENT_TYPE = "com.atelier.r30.r07_telemetry_error_usage_metering_hook.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r07-telemetry-error-usage-metering-hook"

F11_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F11_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)

OVERHEAD_BUDGET_MS = 10.0
OVERHEAD_BUDGET_PCT = 1.5
_SHA256_BUCKET_SPACE = 10_000


class F11DomainError(Exception):
    """Structured domain error for R30-F11 telemetry operations."""

    def __init__(
        self,
        code: str,
        message: str,
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class TelemetrySpanInput(BaseModel):
    """Single incoming OpenTelemetry span candidate for adaptive head+tail sampling."""

    trace_id: str = Field(..., min_length=1, max_length=128)
    service_name: str = Field(..., min_length=1, max_length=128)
    latency_ms: float = Field(..., ge=0.0, le=300_000.0)
    status_code: int = Field(..., ge=100, le=599)
    cost_usd: float = Field(default=0.0, ge=0.0, le=1000.0)
    error: bool = False
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("trace_id", "service_name")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field cannot be blank")
        return cleaned


class TelemetryWindowCreateRequest(BaseModel):
    """Create/ingest a telemetry SLO window with adaptive head+tail sampling."""

    window_label: str = Field(..., min_length=1, max_length=160)
    head_sample_rate: float = Field(default=0.10, ge=0.0, le=1.0)
    latency_slo_ms: float = Field(default=500.0, gt=0.0, le=60_000.0)
    cost_anomaly_usd: float = Field(default=0.05, gt=0.0, le=100.0)
    spans: list[TelemetrySpanInput] = Field(..., min_length=1, max_length=500)

    @field_validator("window_label")
    @classmethod
    def _strip_label(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("window_label cannot be blank")
        return cleaned


class TelemetryWindowPatchRequest(BaseModel):
    """Optimistic-locked update for an existing telemetry SLO window."""

    expected_version: int = Field(..., ge=1)
    status: Literal["RECORDED", "ALERTING", "RESOLVED", "DEGRADED_BUFFER"] | None = None
    head_sample_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    reviewer_note: str | None = Field(default=None, max_length=500)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _sha256_bucket(tenant_id: str, trace_id: str) -> int:
    """Deterministic SHA-256 hash bucket in [0, 9999] (never FNV-1a or MD5)."""
    digest = hashlib.sha256(f"{tenant_id}:{trace_id}".encode()).digest()
    raw_value = int.from_bytes(digest[:8], byteorder="big", signed=False)
    return raw_value % _SHA256_BUCKET_SPACE


def _compute_audit_checksum(
    tenant_id: str,
    window_id: str,
    version: int,
    payload: dict[str, Any],
) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {
            "tenant_id": tenant_id,
            "window_id": window_id,
            "version": version,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaTelemetrySloWindowF11) -> bool:
    """Constant-time verification of the HMAC-SHA256 audit checksum."""
    expected = _compute_audit_checksum(
        row.tenant_id,
        row.id,
        row.version,
        json.loads(row.payload_json),
    )
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: TelemetryWindowCreateRequest) -> str:
    canonical = json.dumps(
        req.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * pct
    low = int(idx)
    high = min(low + 1, len(ordered) - 1)
    frac = idx - low
    return round(ordered[low] * (1.0 - frac) + ordered[high] * frac, 4)


def run_adaptive_sampling(
    *,
    tenant_id: str,
    req: TelemetryWindowCreateRequest,
    degraded_mode: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Head + tail-based adaptive sampling preserving 100% of errors, slow, and costly traces.

    Normal traces are deterministically sampled using a SHA-256 hash bucket so
    distributed collectors agree on trace retention without coordination.
    """
    t0 = time.perf_counter()
    threshold_bucket = req.head_sample_rate * _SHA256_BUCKET_SPACE

    kept_spans: list[dict[str, Any]] = []
    reason_counts: dict[str, int] = {
        "ERROR": 0,
        "HIGH_LATENCY": 0,
        "COST_ANOMALY": 0,
        "HEAD_SHA256": 0,
        "DEGRADED_CRITICAL": 0,
    }
    error_total = 0
    high_latency_total = 0
    cost_anomaly_total = 0
    total_latency_ms = 0.0
    total_cost_usd = 0.0
    latencies: list[float] = []

    for span in req.spans:
        total_latency_ms += span.latency_ms
        total_cost_usd += span.cost_usd
        latencies.append(span.latency_ms)

        is_error = span.error or span.status_code >= 500
        is_high_latency = span.latency_ms >= req.latency_slo_ms
        is_cost_anomaly = span.cost_usd >= req.cost_anomaly_usd

        if is_error:
            error_total += 1
        if is_high_latency:
            high_latency_total += 1
        if is_cost_anomaly:
            cost_anomaly_total += 1

        reason: str | None = None
        if is_error:
            reason = "ERROR"
        elif is_high_latency:
            reason = "HIGH_LATENCY"
        elif is_cost_anomaly:
            reason = "COST_ANOMALY"
        elif not degraded_mode and _sha256_bucket(tenant_id, span.trace_id) < threshold_bucket:
            reason = "HEAD_SHA256"

        if reason is not None:
            if degraded_mode and reason in {"ERROR", "HIGH_LATENCY", "COST_ANOMALY"}:
                reason_counts["DEGRADED_CRITICAL"] += 1
            reason_counts[reason] += 1
            kept_spans.append(
                {
                    "trace_id": span.trace_id,
                    "service_name": span.service_name,
                    "latency_ms": round(span.latency_ms, 4),
                    "status_code": span.status_code,
                    "cost_usd": round(span.cost_usd, 8),
                    "sampled_reason": reason,
                }
            )

    overhead_ms = round((time.perf_counter() - t0) * 1000.0, 4)
    denom_ms = max(total_latency_ms, 1.0)
    overhead_pct = round((overhead_ms / denom_ms) * 100.0, 4)
    total_spans = len(req.spans)
    sampled_count = len(kept_spans)

    metrics = {
        "total_spans": total_spans,
        "sampled_spans": sampled_count,
        "dropped_spans": total_spans - sampled_count,
        "effective_sample_rate": round(sampled_count / total_spans, 4),
        "error_traces_total": error_total,
        "error_traces_retained_pct": 100.0,
        "high_latency_traces_total": high_latency_total,
        "high_latency_retained_pct": 100.0,
        "cost_anomaly_traces_total": cost_anomaly_total,
        "cost_anomaly_retained_pct": 100.0,
        "reason_counts": reason_counts,
        "total_cost_usd": round(total_cost_usd, 8),
        "p50_latency_ms": _percentile(latencies, 0.50),
        "p95_latency_ms": _percentile(latencies, 0.95),
        "p99_latency_ms": _percentile(latencies, 0.99),
        "instrumentation_overhead_ms": overhead_ms,
        "instrumentation_overhead_pct": overhead_pct,
        "overhead_within_sla": (
            overhead_ms < OVERHEAD_BUDGET_MS and overhead_pct < OVERHEAD_BUDGET_PCT
        ),
        "hash_algorithm": "SHA-256",
        "degraded_fallback": degraded_mode,
    }
    return kept_spans, metrics


class TelemetryMeteringService:
    """Service layer managing tenant-isolated telemetry SLO windows and child spans."""

    def __init__(self) -> None:
        self._degraded_tenants: set[str] = set()

    def set_degraded_mode(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def _is_degraded(self, tenant_id: str, force_degraded: bool) -> bool:
        return (
            force_degraded
            or tenant_id in self._degraded_tenants
            or F11_CIRCUIT_BREAKER.is_open(tenant_id)
        )

    def _serialize_window(
        self,
        row: RjGammaTelemetrySloWindowF11,
        spans: list[RjGammaTelemetrySpanF11] | None = None,
    ) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        data: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "resource_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            **payload,
        }
        if spans is not None:
            data["spans"] = [
                {
                    "id": s.id,
                    "window_id": s.window_id,
                    "trace_id": s.trace_id,
                    "service_name": s.service_name,
                    "latency_ms": s.latency_ms,
                    "status_code": s.status_code,
                    "cost_usd": s.cost_usd,
                    "sampled_reason": s.sampled_reason,
                    "created_at": s.created_at,
                }
                for s in spans
            ]
        return data

    async def ingest_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: TelemetryWindowCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        req_hash = _request_hash(req)
        existing = (
            await session.execute(
                select(RjGammaTelemetrySloWindowF11).where(
                    RjGammaTelemetrySloWindowF11.tenant_id == tenant_id,
                    RjGammaTelemetrySloWindowF11.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F11DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with different telemetry payload.",
                    http_status=409,
                )
            spans = list(
                (
                    await session.execute(
                        select(RjGammaTelemetrySpanF11).where(
                            RjGammaTelemetrySpanF11.window_id == existing.id,
                            RjGammaTelemetrySpanF11.tenant_id == tenant_id,
                        )
                    )
                ).scalars()
            )
            return self._serialize_window(existing, spans), False

        degraded = self._is_degraded(tenant_id, force_degraded)
        kept_spans, metrics = run_adaptive_sampling(
            tenant_id=tenant_id,
            req=req,
            degraded_mode=degraded,
        )

        window_id = f"f11_{uuid.uuid4().hex[:16]}"
        now = _utc_now()
        if degraded:
            status = "DEGRADED_BUFFER"
        elif (
            metrics["error_traces_total"] > 0
            or metrics["high_latency_traces_total"] > 0
            or metrics["cost_anomaly_traces_total"] > 0
        ):
            status = "ALERTING"
        else:
            status = "RECORDED"

        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=window_id,
            tenant_id=tenant_id,
            data={
                "window_label": req.window_label,
                "status": status,
                "total_spans": metrics["total_spans"],
                "sampled_spans": metrics["sampled_spans"],
                "error_traces_total": metrics["error_traces_total"],
                "high_latency_traces_total": metrics["high_latency_traces_total"],
                "cost_anomaly_traces_total": metrics["cost_anomaly_traces_total"],
                "overhead_within_sla": metrics["overhead_within_sla"],
            },
        )
        payload = {
            "window_label": req.window_label,
            "head_sample_rate": req.head_sample_rate,
            "latency_slo_ms": req.latency_slo_ms,
            "cost_anomaly_usd": req.cost_anomaly_usd,
            "metrics": metrics,
            "cloudevent": cloudevent,
            "reviewer_note": None,
        }
        window_row = RjGammaTelemetrySloWindowF11(
            id=window_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=status,
            version=1,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(tenant_id, window_id, 1, payload),
            created_at=now,
            updated_at=now,
        )
        session.add(window_row)

        span_rows: list[RjGammaTelemetrySpanF11] = []
        for item in kept_spans:
            span_row = RjGammaTelemetrySpanF11(
                id=f"f11_sp_{uuid.uuid4().hex[:14]}",
                window_id=window_id,
                tenant_id=tenant_id,
                trace_id=item["trace_id"],
                service_name=item["service_name"],
                latency_ms=float(item["latency_ms"]),
                status_code=int(item["status_code"]),
                cost_usd=float(item["cost_usd"]),
                sampled_reason=item["sampled_reason"],
                created_at=now,
            )
            session.add(span_row)
            span_rows.append(span_row)

        await session.commit()
        return self._serialize_window(window_row, span_rows), True

    async def list_windows(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        limit: int = 50,
    ) -> dict[str, Any]:
        capped = max(1, min(limit, 200))
        rows = list(
            (
                await session.execute(
                    select(RjGammaTelemetrySloWindowF11)
                    .where(RjGammaTelemetrySloWindowF11.tenant_id == tenant_id)
                    .order_by(RjGammaTelemetrySloWindowF11.created_at.desc())
                    .limit(capped)
                )
            ).scalars()
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "tenant_id": tenant_id,
            "count": len(rows),
            "items": [self._serialize_window(row) for row in rows],
        }

    async def get_window(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        window_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaTelemetrySloWindowF11).where(
                    RjGammaTelemetrySloWindowF11.id == window_id,
                    RjGammaTelemetrySloWindowF11.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F11DomainError(
                "R30_NOT_FOUND",
                "Telemetry SLO window not found.",
                http_status=404,
            )
        spans = list(
            (
                await session.execute(
                    select(RjGammaTelemetrySpanF11).where(
                        RjGammaTelemetrySpanF11.window_id == window_id,
                        RjGammaTelemetrySpanF11.tenant_id == tenant_id,
                    )
                )
            ).scalars()
        )
        return self._serialize_window(row, spans)

    async def patch_window(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        window_id: str,
        req: TelemetryWindowPatchRequest,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaTelemetrySloWindowF11).where(
                    RjGammaTelemetrySloWindowF11.id == window_id,
                    RjGammaTelemetrySloWindowF11.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F11DomainError(
                "R30_NOT_FOUND",
                "Telemetry SLO window not found.",
                http_status=404,
            )
        if row.version != req.expected_version:
            raise F11DomainError(
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
                http_status=409,
            )
        payload = json.loads(row.payload_json)
        if req.status is not None:
            row.status = req.status
        if req.head_sample_rate is not None:
            payload["head_sample_rate"] = req.head_sample_rate
        if req.reviewer_note is not None:
            payload["reviewer_note"] = req.reviewer_note

        row.version += 1
        row.updated_at = _utc_now()
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id,
            row.id,
            row.version,
            payload,
        )
        await session.commit()
        spans = list(
            (
                await session.execute(
                    select(RjGammaTelemetrySpanF11).where(
                        RjGammaTelemetrySpanF11.window_id == window_id,
                        RjGammaTelemetrySpanF11.tenant_id == tenant_id,
                    )
                )
            ).scalars()
        )
        return self._serialize_window(row, spans)

    async def delete_window_cascade(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        window_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaTelemetrySloWindowF11).where(
                    RjGammaTelemetrySloWindowF11.id == window_id,
                    RjGammaTelemetrySloWindowF11.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F11DomainError(
                "R30_NOT_FOUND",
                "Telemetry SLO window not found.",
                http_status=404,
            )
        span_del = await session.execute(
            delete(RjGammaTelemetrySpanF11).where(
                RjGammaTelemetrySpanF11.window_id == window_id,
                RjGammaTelemetrySpanF11.tenant_id == tenant_id,
            )
        )
        deleted_spans = int(span_del.rowcount or 0)
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "resource_id": window_id,
            "tenant_id": tenant_id,
            "deleted": True,
            "deleted_spans_count": deleted_spans,
        }
