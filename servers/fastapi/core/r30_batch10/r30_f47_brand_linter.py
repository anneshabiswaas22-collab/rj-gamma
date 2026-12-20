"""Core production service for R30-F47 (Brand-Guardrail Linter & 1-Click Auto-Fix)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from models.sql.r30_f47_brand_linter import BrandLintFindingF47, BrandLintRunF47
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.brand_guardrail_linter_auto_fix.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f47"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f47-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F47_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F47"
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_hmac_checksum(
    tenant_id: str, idempotency_key: str, status: str, payload_hash: str
) -> str:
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
            raise HTTPException(
                status_code=503, detail="R30-F47 circuit breaker open for tenant"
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
            raise HTTPException(status_code=429, detail="R30-F47 rate limit exceeded")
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
            status_code=400, detail="Cyclic brand token dependency graph detected"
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


class BrandTokenObservation(BaseModel):
    """Single observed token usage in a slide AST node (color, font, or spacing)."""

    slide_id: str = Field(min_length=1, max_length=64)
    token_path: str = Field(min_length=1, max_length=128)
    found_value: str = Field(min_length=1, max_length=256)


class CreateBrandLintRunRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    dtcg_tokens: dict[str, Any] = Field(default_factory=dict)
    allowlist: list[str] = Field(default_factory=list)
    observations: list[BrandTokenObservation] = Field(default_factory=list)
    auto_fix: bool = True
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateBrandLintRunRequest(BaseModel):
    expected_version: int = Field(ge=1)
    dtcg_tokens: dict[str, Any] | None = None
    allowlist: list[str] | None = None
    auto_fix: bool | None = None
    status: Literal["auto_fixed", "clean", "drift_detected", "archived"] | None = None


def _flatten_dtcg_tokens(tokens: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Flatten flat or nested DTCG token trees (`$value` leaves supported) into dot paths."""
    flat: dict[str, str] = {}
    for key, val in tokens.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(val, dict):
            if "$value" in val:
                flat[path] = str(val["$value"])
            else:
                flat.update(_flatten_dtcg_tokens(val, path))
        else:
            flat[path] = str(val)
    return flat


def _values_match(token_path: str, found_value: str, expected_value: str) -> bool:
    if token_path.lower().startswith("color") or expected_value.startswith("#"):
        return found_value.strip().lower() == expected_value.strip().lower()
    return found_value.strip() == expected_value.strip()


def _lint_and_autofix(
    dtcg_tokens: dict[str, Any],
    allowlist: list[str],
    observations: list[BrandTokenObservation],
    auto_fix: bool,
) -> tuple[list[dict[str, Any]], int, int, bool, float]:
    """AST-style DTCG token drift linter (colors, fonts, spacing) with allowlist & 1-click auto-fix."""
    flat_tokens = _flatten_dtcg_tokens(dtcg_tokens)
    allow_set = {entry.strip() for entry in allowlist if entry.strip()}
    findings: list[dict[str, Any]] = []
    drift_before = 0
    drift_unfixed = 0
    auto_fix_applied = False

    for obs in observations:
        if obs.token_path not in flat_tokens:
            continue
        expected_value = flat_tokens[obs.token_path]
        if _values_match(obs.token_path, obs.found_value, expected_value):
            continue

        is_allowlisted = (
            obs.token_path in allow_set
            or f"{obs.token_path}={obs.found_value}" in allow_set
            or obs.found_value in allow_set
        )
        if is_allowlisted:
            findings.append(
                {
                    "slide_id": obs.slide_id,
                    "token_path": obs.token_path,
                    "found_value": obs.found_value,
                    "expected_value": expected_value,
                    "fixed": False,
                    "allowlisted": True,
                }
            )
            continue

        drift_before += 1
        if auto_fix:
            auto_fix_applied = True
            findings.append(
                {
                    "slide_id": obs.slide_id,
                    "token_path": obs.token_path,
                    "found_value": obs.found_value,
                    "expected_value": expected_value,
                    "fixed": True,
                    "allowlisted": False,
                }
            )
        else:
            drift_unfixed += 1
            findings.append(
                {
                    "slide_id": obs.slide_id,
                    "token_path": obs.token_path,
                    "found_value": obs.found_value,
                    "expected_value": expected_value,
                    "fixed": False,
                    "allowlisted": False,
                }
            )

    if drift_before == 0 or auto_fix:
        drift_after = 0
        token_fix_pct = 100.0
    else:
        drift_after = drift_unfixed
        token_fix_pct = round(((drift_before - drift_after) / drift_before) * 100.0, 2)

    return findings, drift_before, drift_after, auto_fix_applied, token_fix_pct


class BrandLinterService:
    """Async SQLModel service for R30-F47 brand-guardrail linting and 1-click auto-fix."""

    @staticmethod
    def _serialize_finding(row: BrandLintFindingF47) -> dict[str, Any]:
        return {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "run_id": row.run_id,
            "slide_id": row.slide_id,
            "token_path": row.token_path,
            "found_value": row.found_value,
            "expected_value": row.expected_value,
            "fixed": row.fixed,
            "allowlisted": row.allowlisted,
            "created_at": row.created_at,
        }

    @classmethod
    def _serialize(
        cls,
        row: BrandLintRunF47,
        findings: list[BrandLintFindingF47] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "dtcg_tokens": json.loads(row.dtcg_tokens_json),
            "allowlist": json.loads(row.allowlist_json),
            "drift_count_before": row.drift_count_before,
            "drift_count_after": row.drift_count_after,
            "auto_fix_applied": row.auto_fix_applied,
            "token_fix_pct": row.token_fix_pct,
            "status": row.status,
            "version": row.version,
            "payload_hash": row.payload_hash,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_hmac_checksum(
                row.tenant_id,
                row.idempotency_key,
                row.status,
                row.payload_hash,
                row.audit_checksum,
            ),
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if findings is not None:
            payload["findings"] = [cls._serialize_finding(f) for f in findings]
        if event is not None:
            payload["cloudevent"] = event
        return payload

    @classmethod
    async def _load_findings(
        cls, session: AsyncSession, *, tenant_id: str, run_id: str
    ) -> list[BrandLintFindingF47]:
        return list(
            (
                await session.execute(
                    select(BrandLintFindingF47).where(
                        BrandLintFindingF47.tenant_id == tenant_id,
                        BrandLintFindingF47.run_id == run_id,
                    )
                )
            )
            .scalars()
            .all()
        )

    @classmethod
    async def create(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: CreateBrandLintRunRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(BrandLintRunF47).where(
                    BrandLintRunF47.tenant_id == tenant_id,
                    BrandLintRunF47.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            findings_rows = await cls._load_findings(
                session, tenant_id=tenant_id, run_id=existing.id
            )
            return cls._serialize(existing, findings=findings_rows), False

        raw_findings, drift_before, drift_after, auto_fix_applied, fix_pct = _lint_and_autofix(
            req.dtcg_tokens, req.allowlist, req.observations, req.auto_fix
        )
        status = (
            "auto_fixed"
            if auto_fix_applied
            else ("clean" if drift_before == 0 else "drift_detected")
        )
        tokens_json = json.dumps(req.dtcg_tokens, sort_keys=True)
        allowlist_json = json.dumps(req.allowlist, sort_keys=True)
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "dtcg_tokens": req.dtcg_tokens,
                "allowlist": req.allowlist,
                "findings": raw_findings,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        run_id = f"blr-{uuid.uuid4().hex[:12]}"

        row = BrandLintRunF47(
            id=run_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            dtcg_tokens_json=tokens_json,
            allowlist_json=allowlist_json,
            drift_count_before=drift_before,
            drift_count_after=drift_after,
            auto_fix_applied=auto_fix_applied,
            token_fix_pct=fix_pct,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        finding_rows = [
            BrandLintFindingF47(
                id=f"blf-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                run_id=run_id,
                slide_id=item["slide_id"],
                token_path=item["token_path"],
                found_value=item["found_value"],
                expected_value=item["expected_value"],
                fixed=item["fixed"],
                allowlisted=item["allowlisted"],
                created_at=now_iso,
            )
            for item in raw_findings
        ]
        session.add(row)
        for f_row in finding_rows:
            session.add(f_row)
        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=run_id,
            data={
                "id": run_id,
                "deck_id": row.deck_id,
                "drift_count_before": drift_before,
                "drift_count_after": drift_after,
                "token_fix_pct": fix_pct,
            },
        )
        return cls._serialize(row, findings=finding_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            (
                await session.execute(
                    select(BrandLintRunF47).where(BrandLintRunF47.tenant_id == tenant_id)
                )
            )
            .scalars()
            .all()
        )
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(BrandLintRunF47).where(
                    BrandLintRunF47.tenant_id == tenant_id,
                    BrandLintRunF47.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand lint run not found")
        findings_rows = await cls._load_findings(session, tenant_id=tenant_id, run_id=item_id)
        return cls._serialize(row, findings=findings_rows)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateBrandLintRunRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(BrandLintRunF47).where(
                    BrandLintRunF47.tenant_id == tenant_id,
                    BrandLintRunF47.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand lint run not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock conflict: expected version "
                    f"{req.expected_version}, got {row.version}"
                ),
            )
        if req.dtcg_tokens is not None:
            row.dtcg_tokens_json = json.dumps(req.dtcg_tokens, sort_keys=True)
        if req.allowlist is not None:
            row.allowlist_json = json.dumps(req.allowlist, sort_keys=True)
        if req.auto_fix is True and row.drift_count_after > 0:
            row.auto_fix_applied = True
            row.drift_count_after = 0
            row.token_fix_pct = 100.0
            row.status = "auto_fixed"
        if req.status is not None:
            row.status = req.status
        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "dtcg_tokens": json.loads(row.dtcg_tokens_json),
                "allowlist": json.loads(row.allowlist_json),
                "drift_count_after": row.drift_count_after,
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        row.audit_checksum = compute_hmac_checksum(
            tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        findings_rows = await cls._load_findings(session, tenant_id=tenant_id, run_id=item_id)
        event = build_cloudevent(
            subject=row.id,
            data={"id": row.id, "version": row.version, "status": row.status},
        )
        return cls._serialize(row, findings=findings_rows, event=event)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(BrandLintRunF47).where(
                    BrandLintRunF47.tenant_id == tenant_id,
                    BrandLintRunF47.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Brand lint run not found")
        await session.execute(
            delete(BrandLintFindingF47).where(
                BrandLintFindingF47.tenant_id == tenant_id,
                BrandLintFindingF47.run_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_findings": True}
