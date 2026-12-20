"""Layer 2 production domain engine for R30-F31 (Air-Gapped Sovereign Docker/Helm Bundle)."""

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

from models.sql.r30_f31_sovereign_bundle import (
    RjGammaDeploymentDriftEventF31,
    RjGammaDeploymentReleaseMetaF31,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.deploy.sovereign.http.v1"
EVENT_TYPE = "com.atelier.r30.air_gapped_sovereign_docker_helm_bundle.v1"
COLD_BOOT_SLA_SECONDS = 90.0
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RELEASE_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class F31DomainError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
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
    if env_mode in {"prod", "production"}:
        raise F31DomainError(
            500,
            "R30_F31_SECRET_UNCONFIGURED",
            "RJ_GAMMA_SIGNING_SECRET is required in production.",
        )
    return b"rj-gamma-dev-nonprod-f31-key-32b"


def compute_hmac_checksum(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload_hash: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    expected: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload_hash: str,
) -> bool:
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


F31_CIRCUIT_BREAKER = TenantCircuitBreaker(threshold=5, window_seconds=30.0)
F31_RATE_LIMITER = TenantTokenBucketLimiter()


class SovereignReleaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    release_tag: str = Field(min_length=1, max_length=128)
    chart_version: str = Field(default="1.0.0", min_length=1, max_length=64)
    registry_mirror: str = Field(default="registry.sovereign.local/rj-gamma", min_length=1, max_length=256)
    airgapped_mode: bool = True
    replicas: int = Field(default=2, ge=1, le=32)
    enable_tls: bool = True
    image_digest_sha256: str | None = Field(default=None, max_length=71)


class SovereignReleasePatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["SYNCED", "DRIFTED", "RECONCILING", "ARCHIVED"] | None = None
    chart_version: str | None = Field(default=None, min_length=1, max_length=64)
    airgapped_mode: bool | None = None


class SovereignReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component: str = Field(default="api-server", min_length=1, max_length=64)
    observed_digest: str | None = Field(default=None, max_length=71)
    force_reconcile: bool = True


def _normalize_digest(raw: str | None, seed: str) -> str:
    if raw is None or not raw.strip():
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()
    cleaned = raw.strip().lower()
    if cleaned.startswith("sha256:"):
        cleaned = cleaned.split(":", 1)[1]
    if not _SHA256_RE.fullmatch(cleaned):
        raise F31DomainError(
            400,
            "R30_F31_INVALID_DIGEST",
            "image_digest_sha256 must be a valid 64-character lowercase hex SHA-256 digest.",
        )
    return cleaned


def _estimate_cold_boot_seconds(replicas: int, airgapped_mode: bool, degraded: bool) -> float:
    base = 18.0 if airgapped_mode else 26.0
    if degraded:
        base += 14.0
    return round(base + replicas * 4.5, 2)


def generate_helm_values_yaml(
    *,
    release_tag: str,
    chart_version: str,
    registry_mirror: str,
    airgapped_mode: bool,
    image_digest_sha256: str,
    replicas: int,
    enable_tls: bool,
) -> str:
    pull_policy = "IfNotPresent" if airgapped_mode else "Always"
    egress_policy = "deny-all-except-internal" if airgapped_mode else "standard"
    lines = [
        "# Deterministic R30-F31 Air-Gapped Sovereign Helm Values",
        f"releaseTag: {release_tag}",
        f"chartVersion: {chart_version}",
        "global:",
        f"  airgappedMode: {'true' if airgapped_mode else 'false'}",
        f"  registryMirror: {registry_mirror}",
        f"  egressPolicy: {egress_policy}",
        "image:",
        f"  repository: {registry_mirror}/rj-gamma-api",
        f"  tag: {release_tag}",
        f"  digest: sha256:{image_digest_sha256}",
        f"  pullPolicy: {pull_policy}",
        "deployment:",
        f"  replicaCount: {replicas}",
        "  readOnlyRootFilesystem: true",
        "  runAsNonRoot: true",
        "ingress:",
        f"  tlsEnabled: {'true' if enable_tls else 'false'}",
        "security:",
        "  podSecurityStandard: restricted",
        "  networkPolicyEnabled: true",
        "  signatureVerification: hmac-sha256",
    ]
    return "\n".join(lines) + "\n"


def generate_docker_compose_manifest(
    *,
    release_tag: str,
    registry_mirror: str,
    airgapped_mode: bool,
    image_digest_sha256: str,
    replicas: int,
) -> dict[str, Any]:
    return {
        "version": "3.9",
        "x-sovereign-release-tag": release_tag,
        "x-airgapped-mode": airgapped_mode,
        "services": {
            "api-server": {
                "image": f"{registry_mirror}/rj-gamma-api@sha256:{image_digest_sha256}",
                "pull_policy": "never" if airgapped_mode else "if_not_present",
                "read_only": True,
                "deploy": {"replicas": replicas},
                "environment": {
                    "RJ_GAMMA_AIRGAPPED": str(airgapped_mode).lower(),
                    "RJ_GAMMA_RELEASE_TAG": release_tag,
                },
                "networks": ["sovereign_internal"],
            },
            "worker": {
                "image": f"{registry_mirror}/rj-gamma-worker@sha256:{image_digest_sha256}",
                "pull_policy": "never" if airgapped_mode else "if_not_present",
                "read_only": True,
                "networks": ["sovereign_internal"],
            },
        },
        "networks": {
            "sovereign_internal": {
                "internal": airgapped_mode,
                "driver": "bridge",
            }
        },
    }


def build_cloudevent(
    event_id: str,
    tenant_id: str,
    subject: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f31",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize_release(
    release: RjGammaDeploymentReleaseMetaF31,
    drift_events: list[RjGammaDeploymentDriftEventF31],
    *,
    registry_mirror: str = "registry.sovereign.local/rj-gamma",
    replicas: int = 2,
) -> dict[str, Any]:
    cold_boot_est = _estimate_cold_boot_seconds(
        replicas,
        release.airgapped_mode,
        release.degraded_fallback_used,
    )
    compose = generate_docker_compose_manifest(
        release_tag=release.release_tag,
        registry_mirror=registry_mirror,
        airgapped_mode=release.airgapped_mode,
        image_digest_sha256=release.image_digest_sha256,
        replicas=replicas,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "id": release.id,
        "release_id": release.id,
        "tenant_id": release.tenant_id,
        "status": release.status,
        "version": release.version,
        "release_tag": release.release_tag,
        "chart_version": release.chart_version,
        "airgapped_mode": release.airgapped_mode,
        "image_digest_sha256": release.image_digest_sha256,
        "helm_values_yaml": release.helm_values_yaml,
        "docker_compose_manifest": compose,
        "drift_events": [
            {
                "id": d.id,
                "release_id": d.release_id,
                "component": d.component,
                "expected_digest": d.expected_digest,
                "observed_digest": d.observed_digest,
                "reconciled": d.reconciled,
                "created_at": d.created_at,
            }
            for d in drift_events
        ],
        "payload_hash": release.payload_hash,
        "audit_checksum": release.audit_checksum,
        "degraded_fallback_used": release.degraded_fallback_used,
        "cold_boot_estimate_seconds": cold_boot_est,
        "sla_cold_boot_limit_seconds": COLD_BOOT_SLA_SECONDS,
        "sla_ok": cold_boot_est < COLD_BOOT_SLA_SECONDS,
        "cloudevent": build_cloudevent(
            f"evt-{release.id}-v{release.version}",
            release.tenant_id,
            release.id,
            {
                "release_id": release.id,
                "release_tag": release.release_tag,
                "chart_version": release.chart_version,
                "status": release.status,
                "airgapped_mode": release.airgapped_mode,
                "image_digest_sha256": release.image_digest_sha256,
            },
        ),
        "created_at": release.created_at,
        "updated_at": release.updated_at,
    }


class SovereignBundleService:
    async def create_release(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: SovereignReleaseCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F31_RATE_LIMITER.allow(tenant_id):
            raise F31DomainError(
                429,
                "R30_F31_RATE_LIMITED",
                "Per-tenant sovereign bundle rate limit exceeded.",
            )
        if not _RELEASE_TAG_RE.fullmatch(req.release_tag):
            raise F31DomainError(400, "R30_F31_INVALID_RELEASE_TAG", "Invalid release_tag format.")
        if not _SEMVER_RE.fullmatch(req.chart_version):
            raise F31DomainError(400, "R30_F31_INVALID_CHART_VERSION", "chart_version must follow SemVer.")

        digest = _normalize_digest(
            req.image_digest_sha256,
            f"{tenant_id}|{req.release_tag}|{req.chart_version}|{req.registry_mirror}",
        )

        existing = (
            await session.execute(
                select(RjGammaDeploymentReleaseMetaF31).where(
                    RjGammaDeploymentReleaseMetaF31.tenant_id == tenant_id,
                    RjGammaDeploymentReleaseMetaF31.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            drifts = (
                await session.execute(
                    select(RjGammaDeploymentDriftEventF31).where(
                        RjGammaDeploymentDriftEventF31.tenant_id == tenant_id,
                        RjGammaDeploymentDriftEventF31.release_id == existing.id,
                    )
                )
            ).scalars().all()
            return (
                _serialize_release(
                    existing,
                    list(drifts),
                    registry_mirror=req.registry_mirror,
                    replicas=req.replicas,
                ),
                False,
            )

        degraded = F31_CIRCUIT_BREAKER.is_open(tenant_id)
        cold_boot_est = _estimate_cold_boot_seconds(req.replicas, req.airgapped_mode, degraded)
        if cold_boot_est >= COLD_BOOT_SLA_SECONDS:
            raise F31DomainError(
                400,
                "R30_F31_COLD_BOOT_SLA_EXCEEDED",
                f"Estimated cold boot {cold_boot_est}s exceeds SLA limit of {COLD_BOOT_SLA_SECONDS}s.",
            )

        helm_yaml = generate_helm_values_yaml(
            release_tag=req.release_tag,
            chart_version=req.chart_version,
            registry_mirror=req.registry_mirror,
            airgapped_mode=req.airgapped_mode,
            image_digest_sha256=digest,
            replicas=req.replicas,
            enable_tls=req.enable_tls,
        )

        status = "SYNCED"
        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        release_id = f"rel-{uuid.uuid4().hex[:12]}"

        release = RjGammaDeploymentReleaseMetaF31(
            id=release_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=status,
            version=1,
            release_tag=req.release_tag,
            chart_version=req.chart_version,
            airgapped_mode=req.airgapped_mode,
            image_digest_sha256=digest,
            helm_values_yaml=helm_yaml,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(release)
        await session.commit()
        return (
            _serialize_release(
                release,
                [],
                registry_mirror=req.registry_mirror,
                replicas=req.replicas,
            ),
            True,
        )

    async def list_releases(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaDeploymentReleaseMetaF31).where(
                    RjGammaDeploymentReleaseMetaF31.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        return [_serialize_release(r, []) for r in rows]

    async def get_release(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        release_id: str,
    ) -> dict[str, Any]:
        release = (
            await session.execute(
                select(RjGammaDeploymentReleaseMetaF31).where(
                    RjGammaDeploymentReleaseMetaF31.id == release_id,
                    RjGammaDeploymentReleaseMetaF31.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if release is None:
            raise F31DomainError(404, "R30_F31_NOT_FOUND", f"Release '{release_id}' not found.")
        drifts = (
            await session.execute(
                select(RjGammaDeploymentDriftEventF31).where(
                    RjGammaDeploymentDriftEventF31.tenant_id == tenant_id,
                    RjGammaDeploymentDriftEventF31.release_id == release_id,
                )
            )
        ).scalars().all()
        return _serialize_release(release, list(drifts))

    async def patch_release(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        release_id: str,
        req: SovereignReleasePatchRequest,
    ) -> dict[str, Any]:
        release = (
            await session.execute(
                select(RjGammaDeploymentReleaseMetaF31).where(
                    RjGammaDeploymentReleaseMetaF31.id == release_id,
                    RjGammaDeploymentReleaseMetaF31.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if release is None:
            raise F31DomainError(404, "R30_F31_NOT_FOUND", f"Release '{release_id}' not found.")
        if release.version != req.expected_version:
            raise F31DomainError(
                409,
                "R30_F31_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {release.version}.",
            )
        if req.chart_version is not None:
            if not _SEMVER_RE.fullmatch(req.chart_version):
                raise F31DomainError(
                    400,
                    "R30_F31_INVALID_CHART_VERSION",
                    "chart_version must follow SemVer.",
                )
            release.chart_version = req.chart_version
        if req.airgapped_mode is not None:
            release.airgapped_mode = req.airgapped_mode
        if req.status is not None:
            release.status = req.status
        release.helm_values_yaml = generate_helm_values_yaml(
            release_tag=release.release_tag,
            chart_version=release.chart_version,
            registry_mirror="registry.sovereign.local/rj-gamma",
            airgapped_mode=release.airgapped_mode,
            image_digest_sha256=release.image_digest_sha256,
            replicas=2,
            enable_tls=True,
        )
        release.version += 1
        release.updated_at = datetime.now(UTC).isoformat()
        release.audit_checksum = compute_hmac_checksum(
            tenant_id,
            release.idempotency_key,
            release.status,
            release.payload_hash,
        )
        session.add(release)
        await session.commit()
        return await self.get_release(session, tenant_id=tenant_id, release_id=release_id)

    async def reconcile_release(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        release_id: str,
        req: SovereignReconcileRequest,
    ) -> dict[str, Any]:
        if not F31_RATE_LIMITER.allow(tenant_id):
            raise F31DomainError(
                429,
                "R30_F31_RATE_LIMITED",
                "Per-tenant sovereign bundle rate limit exceeded.",
            )
        release = (
            await session.execute(
                select(RjGammaDeploymentReleaseMetaF31).where(
                    RjGammaDeploymentReleaseMetaF31.id == release_id,
                    RjGammaDeploymentReleaseMetaF31.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if release is None:
            raise F31DomainError(404, "R30_F31_NOT_FOUND", f"Release '{release_id}' not found.")

        expected = release.image_digest_sha256
        observed = _normalize_digest(
            req.observed_digest,
            f"drift|{release.id}|{req.component}|{release.version}",
        )
        drifted = not hmac.compare_digest(expected, observed)
        reconciled = bool(req.force_reconcile) or not drifted
        now_iso = datetime.now(UTC).isoformat()

        drift_event = RjGammaDeploymentDriftEventF31(
            id=f"drf-{uuid.uuid4().hex[:12]}",
            release_id=release.id,
            tenant_id=tenant_id,
            component=req.component,
            expected_digest=expected,
            observed_digest=observed,
            reconciled=reconciled,
            created_at=now_iso,
        )
        session.add(drift_event)

        release.status = "SYNCED" if reconciled else "DRIFTED"
        release.version += 1
        release.updated_at = now_iso
        release.audit_checksum = compute_hmac_checksum(
            tenant_id,
            release.idempotency_key,
            release.status,
            release.payload_hash,
        )
        session.add(release)
        await session.commit()
        result = await self.get_release(session, tenant_id=tenant_id, release_id=release_id)
        result["drift_detected"] = drifted
        result["reconciled"] = reconciled
        return result

    async def delete_release(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        release_id: str,
    ) -> dict[str, Any]:
        release = (
            await session.execute(
                select(RjGammaDeploymentReleaseMetaF31).where(
                    RjGammaDeploymentReleaseMetaF31.id == release_id,
                    RjGammaDeploymentReleaseMetaF31.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if release is None:
            raise F31DomainError(404, "R30_F31_NOT_FOUND", f"Release '{release_id}' not found.")
        await session.execute(
            delete(RjGammaDeploymentDriftEventF31).where(
                RjGammaDeploymentDriftEventF31.tenant_id == tenant_id,
                RjGammaDeploymentDriftEventF31.release_id == release_id,
            )
        )
        await session.delete(release)
        await session.commit()
        return {"deleted": True, "release_id": release_id, "schema_version": SCHEMA_VERSION}
