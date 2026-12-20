"""Core production service for R30-F73 (Custom React/Tailwind Slide-Component SDK)."""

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
from models.sql.r30_f73_custom_slide_component_sdk import (
    ComponentSchemaVersionF73,
    CustomSlideComponentF73,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.custom_react_tailwind_slide_component_sdk.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f73"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f73-signing-secret"
ALLOWED_SANDBOX_POLICY = "allow-scripts"
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$")
FORBIDDEN_TSX_PATTERNS: tuple[tuple[str, str], ...] = (
    ("<script", "Inline <script> tags are forbidden in sandboxed TSX components"),
    ("eval(", "eval() is forbidden in sandboxed TSX components"),
    ("function(", "Dynamic Function() constructor is forbidden in sandboxed TSX components"),
    ("dangerouslysetinnerhtml", "dangerouslySetInnerHTML is forbidden in sandboxed TSX components"),
    ("window.top", "Accessing window.top is forbidden in sandboxed TSX components"),
    ("document.cookie", "Accessing document.cookie is forbidden in sandboxed TSX components"),
)


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F73_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Missing production signing secret for R30-F73",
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
                status_code=503,
                detail="R30-F73 circuit breaker open for tenant",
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
            raise HTTPException(status_code=429, detail="R30-F73 rate limit exceeded")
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
            detail="Cyclic component dependency DAG detected",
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


def validate_semver(semver: str) -> str:
    value = semver.strip()
    if not SEMVER_RE.match(value):
        raise HTTPException(status_code=400, detail=f"Invalid semver version: {semver}")
    return value


def validate_sandbox_policy(policy: str) -> str:
    normalized = " ".join(policy.split())
    if normalized != ALLOWED_SANDBOX_POLICY:
        raise HTTPException(
            status_code=400,
            detail=f"Sandbox policy must be strictly '{ALLOWED_SANDBOX_POLICY}'",
        )
    return normalized


def validate_tsx_safety(tsx_source: str) -> str:
    lowered = tsx_source.lower()
    for token, message in FORBIDDEN_TSX_PATTERNS:
        if token in lowered:
            raise HTTPException(status_code=400, detail=message)
    return hashlib.sha256(tsx_source.encode()).hexdigest()


def parse_and_validate_zod_schema(zod_schema_json: str) -> tuple[str, int, str]:
    try:
        parsed = json.loads(zod_schema_json)
    except (TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON/Zod prop schema") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(
            status_code=400,
            detail="JSON/Zod prop schema must be a JSON object",
        )
    props = parsed.get("properties")
    prop_count = len(props) if isinstance(props, dict) else len(parsed)
    canonical = json.dumps(parsed, sort_keys=True)
    schema_sha256 = hashlib.sha256(canonical.encode()).hexdigest()
    return canonical, prop_count, schema_sha256


class CreateCustomSlideComponentRequest(BaseModel):
    component_name: str = Field(min_length=1, max_length=160)
    semver: str = Field(default="1.0.0", min_length=5, max_length=32)
    sandbox_policy: str = Field(default=ALLOWED_SANDBOX_POLICY, min_length=1, max_length=64)
    tsx_source: str = Field(min_length=1, max_length=65536)
    zod_schema_json: str = Field(min_length=2, max_length=16384)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateCustomSlideComponentRequest(BaseModel):
    expected_version: int = Field(ge=1)
    semver: str | None = Field(default=None, min_length=5, max_length=32)
    sandbox_policy: str | None = Field(default=None, min_length=1, max_length=64)
    tsx_source: str | None = Field(default=None, min_length=1, max_length=65536)
    zod_schema_json: str | None = Field(default=None, min_length=2, max_length=16384)
    status: Literal["registered", "published", "deprecated", "archived"] | None = None


class CustomSlideComponentSdkService:
    """Async SQLModel service for R30-F73 Custom React/Tailwind Slide-Component SDK."""

    @staticmethod
    def _serialize(
        row: CustomSlideComponentF73,
        schema_versions: list[ComponentSchemaVersionF73] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "component_name": row.component_name,
            "semver": row.semver,
            "sandbox_policy": row.sandbox_policy,
            "tsx_source_sha256": row.tsx_source_sha256,
            "zod_schema": json.loads(row.zod_schema_json),
            "zod_schema_json": row.zod_schema_json,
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
        if schema_versions is not None:
            payload["schema_versions"] = [
                {
                    "id": v.id,
                    "component_id": v.component_id,
                    "semver": v.semver,
                    "prop_count": v.prop_count,
                    "schema_sha256": v.schema_sha256,
                    "created_at": v.created_at,
                }
                for v in schema_versions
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
        req: CreateCustomSlideComponentRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        semver = validate_semver(req.semver)
        sandbox_policy = validate_sandbox_policy(req.sandbox_policy)
        tsx_sha256 = validate_tsx_safety(req.tsx_source)
        schema_json, prop_count, schema_sha256 = parse_and_validate_zod_schema(
            req.zod_schema_json
        )
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(CustomSlideComponentF73).where(
                    CustomSlideComponentF73.tenant_id == tenant_id,
                    CustomSlideComponentF73.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            versions = list(
                (
                    await session.execute(
                        select(ComponentSchemaVersionF73).where(
                            ComponentSchemaVersionF73.tenant_id == tenant_id,
                            ComponentSchemaVersionF73.component_id == existing.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, schema_versions=versions), False

        canonical = json.dumps(
            {
                "component_name": req.component_name,
                "semver": semver,
                "sandbox_policy": sandbox_policy,
                "tsx_source_sha256": tsx_sha256,
                "zod_schema_json": schema_json,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "registered"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        comp_id = f"cmp-{uuid.uuid4().hex[:12]}"

        row = CustomSlideComponentF73(
            id=comp_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            component_name=req.component_name,
            semver=semver,
            sandbox_policy=sandbox_policy,
            tsx_source_sha256=tsx_sha256,
            zod_schema_json=schema_json,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        schema_row = ComponentSchemaVersionF73(
            id=f"scv-{uuid.uuid4().hex[:12]}",
            component_id=comp_id,
            tenant_id=tenant_id,
            semver=semver,
            prop_count=prop_count,
            schema_sha256=schema_sha256,
            created_at=now_iso,
        )
        session.add(schema_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=comp_id,
            data={
                "tenant_id": tenant_id,
                "component_name": row.component_name,
                "semver": row.semver,
                "sandbox_policy": row.sandbox_policy,
                "prop_count": prop_count,
            },
        )
        return cls._serialize(row, schema_versions=[schema_row], event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(CustomSlideComponentF73)
                    .where(CustomSlideComponentF73.tenant_id == tenant_id)
                    .order_by(CustomSlideComponentF73.created_at.desc())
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
                select(CustomSlideComponentF73).where(
                    CustomSlideComponentF73.tenant_id == tenant_id,
                    CustomSlideComponentF73.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Custom slide component not found")
        versions = list(
            (
                await session.execute(
                    select(ComponentSchemaVersionF73).where(
                        ComponentSchemaVersionF73.tenant_id == tenant_id,
                        ComponentSchemaVersionF73.component_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, schema_versions=versions)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateCustomSlideComponentRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(CustomSlideComponentF73).where(
                    CustomSlideComponentF73.tenant_id == tenant_id,
                    CustomSlideComponentF73.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Custom slide component not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock version conflict: "
                    f"expected {req.expected_version}, actual {row.version}"
                ),
            )

        schema_changed = False
        new_prop_count = 0
        new_schema_sha256 = ""
        if req.semver is not None:
            row.semver = validate_semver(req.semver)
            schema_changed = True
        if req.sandbox_policy is not None:
            row.sandbox_policy = validate_sandbox_policy(req.sandbox_policy)
        if req.tsx_source is not None:
            row.tsx_source_sha256 = validate_tsx_safety(req.tsx_source)
        if req.zod_schema_json is not None:
            schema_json, new_prop_count, new_schema_sha256 = parse_and_validate_zod_schema(
                req.zod_schema_json
            )
            row.zod_schema_json = schema_json
            schema_changed = True
        if req.status is not None:
            row.status = req.status

        canonical = json.dumps(
            {
                "component_name": row.component_name,
                "semver": row.semver,
                "sandbox_policy": row.sandbox_policy,
                "tsx_source_sha256": row.tsx_source_sha256,
                "zod_schema_json": row.zod_schema_json,
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.audit_checksum = compute_hmac_checksum(
            row.tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        now_iso = datetime.now(UTC).isoformat()
        row.version += 1
        row.updated_at = now_iso

        if schema_changed:
            if not new_schema_sha256:
                _, new_prop_count, new_schema_sha256 = parse_and_validate_zod_schema(
                    row.zod_schema_json
                )
            session.add(
                ComponentSchemaVersionF73(
                    id=f"scv-{uuid.uuid4().hex[:12]}",
                    component_id=row.id,
                    tenant_id=tenant_id,
                    semver=row.semver,
                    prop_count=new_prop_count,
                    schema_sha256=new_schema_sha256,
                    created_at=now_iso,
                )
            )

        await session.commit()
        await session.refresh(row)
        versions = list(
            (
                await session.execute(
                    select(ComponentSchemaVersionF73).where(
                        ComponentSchemaVersionF73.tenant_id == tenant_id,
                        ComponentSchemaVersionF73.component_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, schema_versions=versions)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(CustomSlideComponentF73).where(
                    CustomSlideComponentF73.tenant_id == tenant_id,
                    CustomSlideComponentF73.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Custom slide component not found")
        await session.execute(
            delete(ComponentSchemaVersionF73).where(
                ComponentSchemaVersionF73.tenant_id == tenant_id,
                ComponentSchemaVersionF73.component_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
