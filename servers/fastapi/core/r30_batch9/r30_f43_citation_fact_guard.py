"""Layer 2 production domain engine for R30-F43 (Evidence-Anchored Citation & Fact-Guard)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f43_citation_fact_guard import (
    EvidenceCitationF43,
    FactGuardVerdictF43,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.r30.f43.citation_fact_guard.v1"
EVENT_TYPE = "com.atelier.r30.evidence_anchored_citation_fact_guard.v1"
MAX_UNGROUNDED_RATIO = 0.005  # < 0.5% ungrounded numeric claim threshold

_EXTERNAL_LEAK_PATTERNS = (
    re.compile(r"https?://\S+", re.IGNORECASE),
    re.compile(r"ftp://\S+", re.IGNORECASE),
    re.compile(r"\bwww\.\S+", re.IGNORECASE),
    re.compile(r"\b(?:sk|pk|ghp|gho|xox[baprs])-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:api_key|access_token|secret)\s*=\s*\S+", re.IGNORECASE),
)

_NUMERIC_CLAIM_RE = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")


class F43DomainError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _signing_secret() -> bytes:
    env_mode = (
        os.getenv("RJ_GAMMA_ENV")
        or os.getenv("ENVIRONMENT")
        or os.getenv("APP_ENV")
        or os.getenv("ENV")
        or ""
    ).strip().lower()
    raw = os.getenv("RJ_GAMMA_F43_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if raw and len(raw.strip()) >= 16:
        return raw.strip().encode()
    if env_mode == "production":
        raise F43DomainError(
            500,
            "R30_F43_SECRET_UNCONFIGURED",
            "RJ_GAMMA_F43_SECRET or RJ_GAMMA_SIGNING_SECRET is required in production.",
        )
    return b"rj-gamma-dev-nonprod-f43-key-32b"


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
    """Per-tenant sliding-window circuit breaker (5 failures / 30s -> 503)."""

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


class AdaptiveTokenBucketLimiter:
    """Per-tenant adaptive token-bucket rate limiter."""

    def __init__(self, capacity: float = 60.0, refill_per_sec: float = 30.0) -> None:
        self.capacity = float(capacity)
        self.refill_per_sec = float(refill_per_sec)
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


CIRCUIT_BREAKER = TenantCircuitBreaker(threshold=5, window_seconds=30.0)
LIMITER = AdaptiveTokenBucketLimiter(capacity=60.0, refill_per_sec=30.0)


def validate_dag_kahn(edges: list[tuple[str, str]]) -> list[str]:
    """Validate citation dependency chain is acyclic using Kahn's algorithm."""
    if not edges:
        return []
    nodes: set[str] = set()
    adjacency: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = defaultdict(int)
    for src, dst in edges:
        if src == dst:
            raise F43DomainError(
                400,
                "R30_F43_DAG_CYCLE",
                f"Self-referencing cycle detected in citation dependencies: {src} -> {dst}.",
                {"edge": [src, dst]},
            )
        nodes.add(src)
        nodes.add(dst)
        adjacency[src].append(dst)
        indegree[dst] += 1
        indegree.setdefault(src, 0)

    queue: deque[str] = deque(sorted(n for n in nodes if indegree[n] == 0))
    order: list[str] = []
    while queue:
        node = queue.popleft()
        order.append(node)
        for nxt in adjacency[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if len(order) != len(nodes):
        raise F43DomainError(
            400,
            "R30_F43_DAG_CYCLE",
            "Citation dependency chain contains a cycle.",
            {"total_nodes": len(nodes), "resolved_nodes": len(order)},
        )
    return order


def detect_external_leak(text: str) -> str | None:
    """Return matched leak snippet if text contains an external URL or secret token."""
    for pattern in _EXTERNAL_LEAK_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(0)
    return None


def _compute_ungrounded_ratio(claim_text: str, source_chunk_id: str | None, override_ratio: float | None) -> float:
    if override_ratio is not None:
        return round(float(override_ratio), 6)
    if source_chunk_id:
        return 0.0
    numeric_tokens = _NUMERIC_CLAIM_RE.findall(claim_text)
    words = [w for w in claim_text.split() if w]
    if not words:
        return 0.0
    if not numeric_tokens:
        return 0.004  # unverified qualitative claim stays below 0.5% numeric threshold
    return round(min(1.0, len(numeric_tokens) / max(len(words), 1)), 6)


def _format_footnote(slide_index: int, source_chunk_id: str | None) -> tuple[str, bool, str]:
    if source_chunk_id:
        return f"S{slide_index + 1} [chunk:{source_chunk_id}]", False, "Grounded"
    return f"S{slide_index + 1} [Verify]", True, "[Verify]"


class CitationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deck_id: str = Field(min_length=1, max_length=128)
    slide_index: int = Field(default=0, ge=0)
    claim_text: str = Field(min_length=1, max_length=4000)
    source_chunk_id: str | None = Field(default=None, max_length=128)
    ungrounded_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    zero_external_leaks: bool = True
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class CitationPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    claim_text: str | None = Field(default=None, min_length=1, max_length=4000)
    source_chunk_id: str | None = Field(default=None, max_length=128)
    ungrounded_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    zero_external_leaks: bool = True
    status: Literal["GROUNDED", "NEEDS_VERIFY", "FLAGGED", "ARCHIVED"] | None = None
    dependency_edges: list[tuple[str, str]] | None = None


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f43",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize(row: EvidenceCitationF43, verdicts: list[FactGuardVerdictF43]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": row.id,
        "citation_id": row.id,
        "tenant_id": row.tenant_id,
        "deck_id": row.deck_id,
        "slide_index": row.slide_index,
        "claim_text": row.claim_text,
        "source_chunk_id": row.source_chunk_id,
        "footnote_label": row.footnote_label,
        "verify_badge_required": row.verify_badge_required,
        "badge": "[Verify]" if row.verify_badge_required else "Grounded",
        "ungrounded_ratio": row.ungrounded_ratio,
        "threshold_limit": MAX_UNGROUNDED_RATIO,
        "threshold_passed": row.ungrounded_ratio < MAX_UNGROUNDED_RATIO,
        "external_leak_blocked": row.external_leak_blocked,
        "status": row.status,
        "version": row.version,
        "payload_hash": row.payload_hash,
        "audit_checksum": row.audit_checksum,
        "created_by": row.created_by,
        "verdicts": [
            {
                "id": v.id,
                "citation_id": v.citation_id,
                "grounded": v.grounded,
                "badge": v.badge,
                "confidence": v.confidence,
                "detail": json.loads(v.detail_json),
                "created_at": v.created_at,
            }
            for v in verdicts
        ],
        "cloudevent": build_cloudevent(
            f"evt-{row.id}-v{row.version}",
            row.tenant_id,
            row.id,
            {
                "citation_id": row.id,
                "deck_id": row.deck_id,
                "slide_index": row.slide_index,
                "verify_badge_required": row.verify_badge_required,
                "status": row.status,
            },
        ),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


class CitationFactGuardService:
    """Service managing evidence-anchored slide citations and fact-guard verdicts."""

    def _guard_tenant(self, tenant_id: str) -> None:
        if CIRCUIT_BREAKER.is_open(tenant_id):
            raise F43DomainError(
                503,
                "R30_F43_CIRCUIT_OPEN",
                "Circuit breaker is open for this tenant due to repeated failures.",
            )
        if not LIMITER.allow(tenant_id):
            raise F43DomainError(
                429,
                "R30_F43_RATE_LIMITED",
                "Per-tenant citation fact-guard rate limit exceeded.",
            )

    async def create_citation(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: CitationCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        self._guard_tenant(tenant_id)

        validate_dag_kahn(req.dependency_edges)

        leak = detect_external_leak(req.claim_text)
        if leak and req.zero_external_leaks:
            raise F43DomainError(
                400,
                "R30_F43_EXTERNAL_LEAK_BLOCKED",
                "External URL or sensitive token blocked by zero_external_leaks policy.",
                {"matched": leak[:64]},
            )

        existing = (
            await session.execute(
                select(EvidenceCitationF43).where(
                    EvidenceCitationF43.tenant_id == tenant_id,
                    EvidenceCitationF43.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            verdicts = (
                await session.execute(
                    select(FactGuardVerdictF43).where(
                        FactGuardVerdictF43.tenant_id == tenant_id,
                        FactGuardVerdictF43.citation_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize(existing, list(verdicts)), False

        clean_chunk = req.source_chunk_id.strip() if req.source_chunk_id and req.source_chunk_id.strip() else None
        footnote_label, verify_required, badge = _format_footnote(req.slide_index, clean_chunk)
        ratio = _compute_ungrounded_ratio(req.claim_text, clean_chunk, req.ungrounded_ratio)
        status = "NEEDS_VERIFY" if verify_required else "GROUNDED"
        if ratio >= MAX_UNGROUNDED_RATIO and not verify_required:
            status = "FLAGGED"

        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        cit_id = f"cit-{uuid.uuid4().hex[:12]}"

        row = EvidenceCitationF43(
            id=cit_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            slide_index=req.slide_index,
            claim_text=req.claim_text,
            source_chunk_id=clean_chunk,
            footnote_label=footnote_label,
            verify_badge_required=verify_required,
            ungrounded_ratio=ratio,
            external_leak_blocked=bool(leak),
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        verdict = FactGuardVerdictF43(
            id=f"vrd-{uuid.uuid4().hex[:12]}",
            tenant_id=tenant_id,
            citation_id=cit_id,
            grounded=not verify_required,
            badge=badge,
            confidence=0.98 if not verify_required else 0.35,
            detail_json=json.dumps(
                {
                    "source_chunk_id": clean_chunk,
                    "footnote_label": footnote_label,
                    "ungrounded_ratio": ratio,
                    "threshold_passed": ratio < MAX_UNGROUNDED_RATIO,
                },
                sort_keys=True,
            ),
            created_at=now_iso,
        )
        session.add(row)
        session.add(verdict)
        await session.commit()
        return _serialize(row, [verdict]), True

    async def list_citations(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(select(EvidenceCitationF43).where(EvidenceCitationF43.tenant_id == tenant_id))
        ).scalars().all()
        results: list[dict[str, Any]] = []
        for row in rows:
            verdicts = (
                await session.execute(
                    select(FactGuardVerdictF43).where(
                        FactGuardVerdictF43.tenant_id == tenant_id,
                        FactGuardVerdictF43.citation_id == row.id,
                    )
                )
            ).scalars().all()
            results.append(_serialize(row, list(verdicts)))
        return results

    async def get_citation(self, session: AsyncSession, *, tenant_id: str, citation_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(EvidenceCitationF43).where(
                    EvidenceCitationF43.id == citation_id,
                    EvidenceCitationF43.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F43DomainError(404, "R30_F43_NOT_FOUND", f"Citation '{citation_id}' not found.")
        verdicts = (
            await session.execute(
                select(FactGuardVerdictF43).where(
                    FactGuardVerdictF43.tenant_id == tenant_id,
                    FactGuardVerdictF43.citation_id == citation_id,
                )
            )
        ).scalars().all()
        return _serialize(row, list(verdicts))

    async def patch_citation(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        citation_id: str,
        req: CitationPatchRequest,
    ) -> dict[str, Any]:
        self._guard_tenant(tenant_id)
        if req.dependency_edges is not None:
            validate_dag_kahn(req.dependency_edges)

        row = (
            await session.execute(
                select(EvidenceCitationF43).where(
                    EvidenceCitationF43.id == citation_id,
                    EvidenceCitationF43.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F43DomainError(404, "R30_F43_NOT_FOUND", f"Citation '{citation_id}' not found.")
        if row.version != req.expected_version:
            raise F43DomainError(
                409,
                "R30_F43_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
            )

        if req.claim_text is not None:
            leak = detect_external_leak(req.claim_text)
            if leak and req.zero_external_leaks:
                raise F43DomainError(
                    400,
                    "R30_F43_EXTERNAL_LEAK_BLOCKED",
                    "External URL or sensitive token blocked by zero_external_leaks policy.",
                    {"matched": leak[:64]},
                )
            row.claim_text = req.claim_text
            row.external_leak_blocked = bool(leak)

        if "source_chunk_id" in req.model_fields_set:
            clean_chunk = req.source_chunk_id.strip() if req.source_chunk_id and req.source_chunk_id.strip() else None
            row.source_chunk_id = clean_chunk

        footnote_label, verify_required, badge = _format_footnote(row.slide_index, row.source_chunk_id)
        row.footnote_label = footnote_label
        row.verify_badge_required = verify_required
        row.ungrounded_ratio = _compute_ungrounded_ratio(row.claim_text, row.source_chunk_id, req.ungrounded_ratio)

        if req.status is not None:
            row.status = req.status
        else:
            row.status = "NEEDS_VERIFY" if verify_required else "GROUNDED"

        row.version += 1
        now_iso = datetime.now(UTC).isoformat()
        row.updated_at = now_iso
        row.audit_checksum = compute_hmac_checksum(tenant_id, row.idempotency_key, row.status, row.payload_hash)

        verdict = FactGuardVerdictF43(
            id=f"vrd-{uuid.uuid4().hex[:12]}",
            tenant_id=tenant_id,
            citation_id=row.id,
            grounded=not verify_required,
            badge=badge,
            confidence=0.98 if not verify_required else 0.35,
            detail_json=json.dumps(
                {
                    "version": row.version,
                    "source_chunk_id": row.source_chunk_id,
                    "ungrounded_ratio": row.ungrounded_ratio,
                },
                sort_keys=True,
            ),
            created_at=now_iso,
        )
        session.add(row)
        session.add(verdict)
        await session.commit()
        return await self.get_citation(session, tenant_id=tenant_id, citation_id=citation_id)

    async def delete_citation(self, session: AsyncSession, *, tenant_id: str, citation_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(EvidenceCitationF43).where(
                    EvidenceCitationF43.id == citation_id,
                    EvidenceCitationF43.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F43DomainError(404, "R30_F43_NOT_FOUND", f"Citation '{citation_id}' not found.")
        await session.execute(
            delete(FactGuardVerdictF43).where(
                FactGuardVerdictF43.tenant_id == tenant_id,
                FactGuardVerdictF43.citation_id == citation_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "citation_id": citation_id, "schema_version": SCHEMA_VERSION}

    async def stream_events(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
    ) -> AsyncGenerator[str, None]:
        items = await self.list_citations(session, tenant_id=tenant_id)
        for item in items:
            yield f"event: {EVENT_TYPE}\ndata: {json.dumps(item['cloudevent'])}\n\n"
        if not items:
            heartbeat = build_cloudevent(
                f"evt-heartbeat-{uuid.uuid4().hex[:8]}",
                tenant_id,
                "stream",
                {"status": "IDLE", "count": 0},
            )
            yield f"event: {EVENT_TYPE}\ndata: {json.dumps(heartbeat)}\n\n"
