"""Layer 2 production domain engine for R30-F15 (Automated Contract, Load & Regression CI Suite)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f15_ci_suite import (
    RjGammaCiDriftFindingF15,
    RjGammaCiQualitySnapshotF15,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "internal.core.v1"
EVENT_TYPE = "com.atelier.r30.automated_contract_load_regression_ci_suite.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/automated-contract-load-regression-ci-suite"
MAX_PIPELINE_RUNTIME_SECONDS = 480.0

F15_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F15_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(failure_threshold=5, window_seconds=30.0)


class F15DomainError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class IdorProbeCase(BaseModel):
    endpoint: str = Field(..., min_length=1, max_length=256)
    owner_tenant: str = Field(..., min_length=1, max_length=64)
    attacker_tenant: str = Field(..., min_length=1, max_length=64)
    observed_status_code: int = Field(..., ge=100, le=599)


class LoadBenchmarkSample(BaseModel):
    endpoint: str = Field(..., min_length=1, max_length=256)
    p95_latency_ms: float = Field(..., ge=0.0)
    error_rate_pct: float = Field(..., ge=0.0, le=100.0)
    sla_p95_budget_ms: float = Field(default=250.0, gt=0.0)


class CiSnapshotRequest(BaseModel):
    suite_name: str = Field(..., min_length=2, max_length=128)
    baseline_schema: dict[str, str] = Field(default_factory=dict)
    candidate_schema: dict[str, str] = Field(default_factory=dict)
    idor_probes: list[IdorProbeCase] = Field(default_factory=list)
    load_samples: list[LoadBenchmarkSample] = Field(default_factory=list)
    pipeline_runtime_seconds: float = Field(default=42.0, ge=0.0, le=3600.0)


class CiSnapshotPatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    status: Literal["PASSED", "FAILED", "WAIVED", "DEGRADED_FALLBACK"] | None = None
    waiver_reason: str | None = Field(default=None, max_length=500)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def detect_schema_drift(baseline: dict[str, str], candidate: dict[str, str]) -> list[dict[str, str]]:
    """Detect breaking OpenAPI/Pact schema drift (removed fields or incompatible type changes)."""
    findings: list[dict[str, str]] = []
    for path_key in sorted(baseline):
        if path_key not in candidate:
            findings.append(
                {
                    "finding_type": "SCHEMA_FIELD_REMOVED",
                    "severity": "BREAKING",
                    "path_key": path_key,
                    "detail": f"Contract field '{path_key}' ({baseline[path_key]}) removed in candidate.",
                }
            )
        elif baseline[path_key] != candidate[path_key]:
            findings.append(
                {
                    "finding_type": "SCHEMA_TYPE_CHANGED",
                    "severity": "BREAKING",
                    "path_key": path_key,
                    "detail": f"Contract field '{path_key}' changed type from {baseline[path_key]} to {candidate[path_key]}.",
                }
            )
    for path_key in sorted(candidate):
        if path_key not in baseline:
            findings.append(
                {
                    "finding_type": "SCHEMA_FIELD_ADDED",
                    "severity": "INFO",
                    "path_key": path_key,
                    "detail": f"Additive contract field '{path_key}' ({candidate[path_key]}) introduced.",
                }
            )
    return findings


def evaluate_idor_matrix(probes: list[IdorProbeCase]) -> list[dict[str, str]]:
    """Property-based IDOR fuzz verifier: cross-tenant probes MUST return 403 or 404."""
    findings: list[dict[str, str]] = []
    for probe in probes:
        if probe.owner_tenant != probe.attacker_tenant and probe.observed_status_code not in {401, 403, 404}:
            findings.append(
                {
                    "finding_type": "IDOR_CROSS_TENANT_LEAK",
                    "severity": "CRITICAL",
                    "path_key": probe.endpoint,
                    "detail": (
                        f"Cross-tenant access from '{probe.attacker_tenant}' to '{probe.owner_tenant}' "
                        f"returned HTTP {probe.observed_status_code} instead of 403/404."
                    ),
                }
            )
    return findings


def evaluate_load_sla(samples: list[LoadBenchmarkSample]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for sample in samples:
        if sample.p95_latency_ms > sample.sla_p95_budget_ms or sample.error_rate_pct > 1.0:
            findings.append(
                {
                    "finding_type": "LOAD_SLA_BREACH",
                    "severity": "HIGH",
                    "path_key": sample.endpoint,
                    "detail": (
                        f"P95 {sample.p95_latency_ms}ms (budget {sample.sla_p95_budget_ms}ms), "
                        f"error rate {sample.error_rate_pct}%."
                    ),
                }
            )
    return findings


def _compute_audit_checksum(tenant_id: str, snap_id: str, version: int, payload: dict[str, Any]) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {"tenant_id": tenant_id, "snapshot_id": snap_id, "version": version, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaCiQualitySnapshotF15) -> bool:
    expected = _compute_audit_checksum(row.tenant_id, row.id, row.version, json.loads(row.payload_json))
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: CiSnapshotRequest) -> str:
    canonical = json.dumps(req.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


class AutomatedCiSuiteService:
    def __init__(self) -> None:
        self._degraded_tenants: set[str] = set()

    def set_degraded_mode(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def _is_degraded(self, tenant_id: str, force_degraded: bool) -> bool:
        return force_degraded or tenant_id in self._degraded_tenants or F15_CIRCUIT_BREAKER.is_open(tenant_id)

    def _serialize(self, row: RjGammaCiQualitySnapshotF15) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "snapshot_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "suite_name": row.suite_name,
            "breaking_drift_count": row.breaking_drift_count,
            "idor_violations_count": row.idor_violations_count,
            "pipeline_runtime_seconds": row.pipeline_runtime_seconds,
            "sla_within_8_min": row.pipeline_runtime_seconds <= MAX_PIPELINE_RUNTIME_SECONDS,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            **payload,
        }

    async def evaluate_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: CiSnapshotRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        req_hash = _request_hash(req)
        existing = (
            await session.execute(
                select(RjGammaCiQualitySnapshotF15).where(
                    RjGammaCiQualitySnapshotF15.tenant_id == tenant_id,
                    RjGammaCiQualitySnapshotF15.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F15DomainError("R30_IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with different payload.", 409)
            return self._serialize(existing), False

        t0 = time.perf_counter()
        degraded = self._is_degraded(tenant_id, force_degraded)
        drift_findings = detect_schema_drift(req.baseline_schema, req.candidate_schema)
        idor_findings = evaluate_idor_matrix(req.idor_probes)
        load_findings = [] if degraded else evaluate_load_sla(req.load_samples)
        all_findings = drift_findings + idor_findings + load_findings

        breaking_drift = sum(1 for f in drift_findings if f["severity"] == "BREAKING")
        idor_violations = len(idor_findings)
        load_breaches = len(load_findings)
        runtime_breach = req.pipeline_runtime_seconds > MAX_PIPELINE_RUNTIME_SECONDS

        if degraded:
            status = "DEGRADED_FALLBACK"
        elif breaking_drift > 0 or idor_violations > 0 or load_breaches > 0 or runtime_breach:
            status = "FAILED"
        else:
            status = "PASSED"

        eval_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        snap_id = f"f15_{uuid.uuid4().hex[:16]}"
        now = _utc_now()
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=snap_id,
            tenant_id=tenant_id,
            data={
                "suite_name": req.suite_name,
                "status": status,
                "breaking_drift_count": breaking_drift,
                "idor_violations_count": idor_violations,
            },
        )
        payload = {
            "evaluation_ms": eval_ms,
            "degraded_fallback": degraded,
            "load_breaches_count": load_breaches,
            "findings": all_findings,
            "waiver_reason": None,
            "cloudevent": cloudevent,
        }
        row = RjGammaCiQualitySnapshotF15(
            id=snap_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=status,
            version=1,
            suite_name=req.suite_name,
            breaking_drift_count=breaking_drift,
            idor_violations_count=idor_violations,
            pipeline_runtime_seconds=req.pipeline_runtime_seconds,
            is_deleted=False,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(tenant_id, snap_id, 1, payload),
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        for finding in all_findings:
            session.add(
                RjGammaCiDriftFindingF15(
                    id=f"f15_fnd_{uuid.uuid4().hex[:14]}",
                    snapshot_id=snap_id,
                    tenant_id=tenant_id,
                    finding_type=finding["finding_type"],
                    severity=finding["severity"],
                    path_key=finding["path_key"],
                    detail=finding["detail"],
                    created_at=now,
                )
            )
        await session.commit()
        return self._serialize(row), True

    async def list_snapshots(self, *, session: AsyncSession, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaCiQualitySnapshotF15)
                .where(
                    RjGammaCiQualitySnapshotF15.tenant_id == tenant_id,
                    RjGammaCiQualitySnapshotF15.is_deleted.is_(False),
                )
                .order_by(RjGammaCiQualitySnapshotF15.created_at.desc())
            )
        ).scalars().all()
        return [self._serialize(r) for r in rows]

    async def get_snapshot(self, *, session: AsyncSession, tenant_id: str, snapshot_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaCiQualitySnapshotF15).where(
                    RjGammaCiQualitySnapshotF15.id == snapshot_id,
                    RjGammaCiQualitySnapshotF15.tenant_id == tenant_id,
                    RjGammaCiQualitySnapshotF15.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F15DomainError("R30_NOT_FOUND", "CI quality snapshot not found.", 404)
        return self._serialize(row)

    async def patch_snapshot(
        self, *, session: AsyncSession, tenant_id: str, snapshot_id: str, req: CiSnapshotPatchRequest
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaCiQualitySnapshotF15).where(
                    RjGammaCiQualitySnapshotF15.id == snapshot_id,
                    RjGammaCiQualitySnapshotF15.tenant_id == tenant_id,
                    RjGammaCiQualitySnapshotF15.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F15DomainError("R30_NOT_FOUND", "CI quality snapshot not found.", 404)
        if row.version != req.expected_version:
            raise F15DomainError("R30_VERSION_CONFLICT", f"Expected version {req.expected_version}, found {row.version}.", 409)
        payload = json.loads(row.payload_json)
        if req.status is not None:
            row.status = req.status
        if req.waiver_reason is not None:
            payload["waiver_reason"] = req.waiver_reason
        row.version += 1
        row.updated_at = _utc_now()
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(row.tenant_id, row.id, row.version, payload)
        await session.commit()
        return self._serialize(row)

    async def delete_snapshot_preserving_findings(
        self, *, session: AsyncSession, tenant_id: str, snapshot_id: str
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaCiQualitySnapshotF15).where(
                    RjGammaCiQualitySnapshotF15.id == snapshot_id,
                    RjGammaCiQualitySnapshotF15.tenant_id == tenant_id,
                    RjGammaCiQualitySnapshotF15.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F15DomainError("R30_NOT_FOUND", "CI quality snapshot not found.", 404)
        row.is_deleted = True
        row.status = "DELETED"
        row.version += 1
        row.updated_at = _utc_now()
        row.audit_checksum = _compute_audit_checksum(row.tenant_id, row.id, row.version, json.loads(row.payload_json))
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "snapshot_id": snapshot_id,
            "tenant_id": tenant_id,
            "deleted": True,
            "findings_audit_preserved": True,
        }
