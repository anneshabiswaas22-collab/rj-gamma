"""Core production service for R30-F61 (Sovereign Air-Gapped Self-Hosted Deck Stack)."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import HTTPException
from models.sql.r30_f61_sovereign_deck_stack import (
    AirgapEgressAuditF61,
    SovereignDeploymentF61,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.sovereign_air_gapped_self_hosted_deck_stack.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f61"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f61-signing-secret"

INTERNAL_HOST_SUFFIXES = (".local", ".internal", ".svc.cluster.local", ".svc", ".lan", ".corp")


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F61_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(status_code=500, detail="Missing production signing secret for R30-F61")
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_attestation_hmac(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    model_digest_sha256: str,
    manifest_sha256: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{model_digest_sha256}|{manifest_sha256}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_attestation_hmac(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    model_digest_sha256: str,
    manifest_sha256: str,
    expected: str,
) -> bool:
    computed = compute_attestation_hmac(
        tenant_id, idempotency_key, status, model_digest_sha256, manifest_sha256
    )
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
            raise HTTPException(status_code=503, detail="R30-F61 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F61 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic deployment dependency DAG detected")


def _is_internal_host(host: str) -> bool:
    normalized = host.strip().lower().rstrip(".")
    if not normalized:
        return True
    if normalized == "localhost":
        return True
    if any(normalized.endswith(suffix) for suffix in INTERNAL_HOST_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(normalized)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified
    except ValueError:
        return "." not in normalized


def verify_airgap_egress_policy(
    policy: str,
    egress_endpoints: list[str],
) -> list[str]:
    """Reject external public endpoints in zero_egress mode (HTTP 400)."""
    violations: list[str] = []
    for raw in egress_endpoints:
        target = raw.strip()
        if not target:
            continue
        parsed = urlparse(target if "://" in target else f"http://{target}")
        host = parsed.hostname or target
        if not _is_internal_host(host):
            violations.append(target)
    if policy == "zero_egress" and violations:
        raise HTTPException(
            status_code=400,
            detail=f"Zero-egress policy violation: external endpoints blocked ({', '.join(violations)})",
        )
    return violations


def generate_manifest_yaml(
    *,
    deployment_id: str,
    deployment_name: str,
    tenant_id: str,
    runtime_engine: str,
    model_digest_sha256: str,
    storage_backend: str,
    airgap_egress_policy: str,
    helm_chart_version: str,
) -> str:
    """Generate deterministic Helm/Docker air-gapped deployment manifest YAML."""
    egress_block = (
        "  egress:\n    - to:\n        - namespaceSelector: {}\n"
        if airgap_egress_policy == "zero_egress"
        else "  egress: [] # allowlist_only enforced at gateway\n"
    )
    return (
        f"apiVersion: atelier.sovereign/v1\n"
        f"kind: SovereignDeckStack\n"
        f"metadata:\n"
        f"  name: {deployment_name}\n"
        f"  labels:\n"
        f"    deployment_id: {deployment_id}\n"
        f"    tenant_id: {tenant_id}\n"
        f"    helm_chart_version: {helm_chart_version}\n"
        f"spec:\n"
        f"  runtimeEngine: {runtime_engine}\n"
        f"  modelDigestSha256: {model_digest_sha256}\n"
        f"  storageBackend: {storage_backend}\n"
        f"  airgapEgressPolicy: {airgap_egress_policy}\n"
        f"  networkPolicy:\n"
        f"{egress_block}"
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


class CreateSovereignDeploymentRequest(BaseModel):
    deployment_name: str = Field(min_length=2, max_length=128)
    runtime_engine: Literal["ollama", "vllm", "tgi"] = "ollama"
    model_digest_sha256: str = Field(min_length=64, max_length=64)
    storage_backend: Literal["minio", "ceph", "local_s3"] = "minio"
    airgap_egress_policy: Literal["zero_egress", "allowlist_only"] = "zero_egress"
    helm_chart_version: str = Field(default="1.0.0", min_length=1, max_length=32)
    egress_endpoints: list[str] = Field(default_factory=list)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateSovereignDeploymentRequest(BaseModel):
    expected_version: int = Field(ge=1)
    helm_chart_version: str | None = Field(default=None, min_length=1, max_length=32)
    airgap_egress_policy: Literal["zero_egress", "allowlist_only"] | None = None
    egress_endpoints: list[str] | None = None
    status: Literal["active", "paused", "decommissioned"] | None = None


class SovereignDeckStackService:
    """Async SQLModel service for R30-F61 Sovereign Air-Gapped Self-Hosted Deck Stack."""

    @staticmethod
    def _serialize(
        row: SovereignDeploymentF61,
        *,
        audits: list[AirgapEgressAuditF61] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        manifest_sha = hashlib.sha256(row.manifest_yaml.encode()).hexdigest()
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "deployment_name": row.deployment_name,
            "runtime_engine": row.runtime_engine,
            "model_digest_sha256": row.model_digest_sha256,
            "storage_backend": row.storage_backend,
            "airgap_egress_policy": row.airgap_egress_policy,
            "helm_chart_version": row.helm_chart_version,
            "dependency_graph": json.loads(row.dependency_graph_json or "{}"),
            "manifest_yaml": row.manifest_yaml,
            "manifest_sha256": manifest_sha,
            "attestation_hmac": row.attestation_hmac,
            "attestation_valid": verify_attestation_hmac(
                row.tenant_id,
                row.idempotency_key,
                row.status,
                row.model_digest_sha256,
                manifest_sha,
                row.attestation_hmac,
            ),
            "status": row.status,
            "version": row.version,
            "idempotency_key": row.idempotency_key,
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if audits is not None:
            payload["audits"] = [
                {
                    "id": a.id,
                    "deployment_id": a.deployment_id,
                    "probe_target": a.probe_target,
                    "blocked_egress_count": a.blocked_egress_count,
                    "compliance_status": a.compliance_status,
                    "evidence_sha256": a.evidence_sha256,
                    "audited_at": a.audited_at,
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
        actor_id: str,
        idempotency_key: str,
        req: CreateSovereignDeploymentRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)
        violations = verify_airgap_egress_policy(req.airgap_egress_policy, req.egress_endpoints)

        existing = (
            await session.execute(
                select(SovereignDeploymentF61).where(
                    SovereignDeploymentF61.tenant_id == tenant_id,
                    SovereignDeploymentF61.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            audits = list(
                (
                    await session.execute(
                        select(AirgapEgressAuditF61).where(
                            AirgapEgressAuditF61.tenant_id == tenant_id,
                            AirgapEgressAuditF61.deployment_id == existing.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, audits=audits), False

        did = f"sov-{uuid.uuid4().hex[:12]}"
        status = "active"
        manifest_yaml = generate_manifest_yaml(
            deployment_id=did,
            deployment_name=req.deployment_name,
            tenant_id=tenant_id,
            runtime_engine=req.runtime_engine,
            model_digest_sha256=req.model_digest_sha256,
            storage_backend=req.storage_backend,
            airgap_egress_policy=req.airgap_egress_policy,
            helm_chart_version=req.helm_chart_version,
        )
        manifest_sha = hashlib.sha256(manifest_yaml.encode()).hexdigest()
        attestation = compute_attestation_hmac(
            tenant_id, idempotency_key, status, req.model_digest_sha256, manifest_sha
        )
        now_iso = datetime.now(UTC).isoformat()
        dep_graph_json = json.dumps(
            {
                "nodes": req.dependency_nodes,
                "edges": [list(e) for e in req.dependency_edges],
            },
            sort_keys=True,
        )

        row = SovereignDeploymentF61(
            id=did,
            tenant_id=tenant_id,
            deployment_name=req.deployment_name,
            runtime_engine=req.runtime_engine,
            model_digest_sha256=req.model_digest_sha256,
            storage_backend=req.storage_backend,
            airgap_egress_policy=req.airgap_egress_policy,
            helm_chart_version=req.helm_chart_version,
            dependency_graph_json=dep_graph_json,
            manifest_yaml=manifest_yaml,
            attestation_hmac=attestation,
            status=status,
            version=1,
            idempotency_key=idempotency_key,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        probe_target = req.egress_endpoints[0] if req.egress_endpoints else "cluster.internal"
        compliance_status = "violation" if violations else "compliant"
        evidence_sha = hashlib.sha256(
            f"{did}|{probe_target}|{compliance_status}|{manifest_sha}".encode()
        ).hexdigest()
        audit_row = AirgapEgressAuditF61(
            id=f"aud-{uuid.uuid4().hex[:12]}",
            deployment_id=did,
            tenant_id=tenant_id,
            probe_target=probe_target[:256],
            blocked_egress_count=len(violations),
            compliance_status=compliance_status,
            evidence_sha256=evidence_sha,
            audited_at=now_iso,
        )
        session.add(row)
        session.add(audit_row)
        await session.commit()
        await session.refresh(row)
        await session.refresh(audit_row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=did,
            data={
                "id": did,
                "runtime_engine": row.runtime_engine,
                "storage_backend": row.storage_backend,
                "airgap_egress_policy": row.airgap_egress_policy,
                "compliance_status": compliance_status,
            },
        )
        return cls._serialize(row, audits=[audit_row], event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(SovereignDeploymentF61).where(
                    SovereignDeploymentF61.tenant_id == tenant_id
                )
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
                select(SovereignDeploymentF61).where(
                    SovereignDeploymentF61.tenant_id == tenant_id,
                    SovereignDeploymentF61.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Sovereign deployment not found")
        audits = list(
            (
                await session.execute(
                    select(AirgapEgressAuditF61).where(
                        AirgapEgressAuditF61.tenant_id == tenant_id,
                        AirgapEgressAuditF61.deployment_id == item_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, audits=audits)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateSovereignDeploymentRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(SovereignDeploymentF61).where(
                    SovereignDeploymentF61.tenant_id == tenant_id,
                    SovereignDeploymentF61.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Sovereign deployment not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock conflict: expected version {req.expected_version}, got {row.version}",
            )
        new_policy = req.airgap_egress_policy or row.airgap_egress_policy
        if req.egress_endpoints is not None:
            verify_airgap_egress_policy(new_policy, req.egress_endpoints)
        if req.helm_chart_version is not None:
            row.helm_chart_version = req.helm_chart_version
        if req.airgap_egress_policy is not None:
            row.airgap_egress_policy = req.airgap_egress_policy
        if req.status is not None:
            row.status = req.status
        row.manifest_yaml = generate_manifest_yaml(
            deployment_id=row.id,
            deployment_name=row.deployment_name,
            tenant_id=row.tenant_id,
            runtime_engine=row.runtime_engine,
            model_digest_sha256=row.model_digest_sha256,
            storage_backend=row.storage_backend,
            airgap_egress_policy=row.airgap_egress_policy,
            helm_chart_version=row.helm_chart_version,
        )
        manifest_sha = hashlib.sha256(row.manifest_yaml.encode()).hexdigest()
        row.attestation_hmac = compute_attestation_hmac(
            tenant_id,
            row.idempotency_key,
            row.status,
            row.model_digest_sha256,
            manifest_sha,
        )
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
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
                select(SovereignDeploymentF61).where(
                    SovereignDeploymentF61.tenant_id == tenant_id,
                    SovereignDeploymentF61.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Sovereign deployment not found")
        await session.execute(
            delete(AirgapEgressAuditF61).where(
                AirgapEgressAuditF61.tenant_id == tenant_id,
                AirgapEgressAuditF61.deployment_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_audits": True}
