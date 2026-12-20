"""Core domain engine & async repository for R30-F80 (Autonomous Natural-Language AI Execution Engine)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException, status
from models.sql.r30_f80_autonomous_nl_execution import (
    NlExecutionPlanF80,
    NlExecutionStepF80,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

ALLOWED_RISK_TIERS = frozenset({"low", "medium", "high"})
ALLOWED_STATUSES = frozenset({"planned", "executing", "completed", "halted", "rolled_back"})
ALLOWED_ACTIONS = frozenset({"query_bi", "patch_slide", "export_pptx", "send_external", "delete_deck"})
HIGH_RISK_ACTIONS = frozenset({"send_external", "delete_deck"})


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _signing_secret() -> bytes:
    env = os.getenv("RJ_GAMMA_ENV", "development").strip().lower()
    raw = os.getenv("RJ_GAMMA_SIGNING_SECRET", "").strip()
    if not raw:
        if env == "production":
            raise RuntimeError("RJ_GAMMA_SIGNING_SECRET must be set in production")
        raw = "rj-gamma-dev-nonprod-f80-signing-key"
    return raw.encode("utf-8")


def _aes256_key() -> bytes:
    return hashlib.sha256(_signing_secret() + b":f80:aes256gcm").digest()


def encrypt_context_aes256_gcm(plaintext: str) -> str:
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_aes256_key()).encrypt(nonce, plaintext.encode("utf-8"), b"r30-f80-nl-context")
    return base64.b64encode(nonce + ct).decode("ascii")


def compute_sha256(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def compute_hmac_sha256(message: str) -> str:
    return hmac.new(_signing_secret(), message.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_hmac_sha256(message: str, signature: str) -> bool:
    expected = compute_hmac_sha256(message)
    return hmac.compare_digest(expected, signature)


def validate_dag_acyclic(edges: list[list[str]]) -> list[str]:
    """Kahn's topological sort; raises HTTP 400 if execution DAG contains a cycle."""
    if not edges:
        return []
    indegree: dict[str, int] = defaultdict(int)
    graph: dict[str, list[str]] = defaultdict(list)
    nodes: set[str] = set()
    for pair in edges:
        if len(pair) != 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Each dependency edge must have exactly 2 nodes [from, to].",
            )
        src, dst = pair[0].strip(), pair[1].strip()
        if not src or not dst:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Dependency edge nodes cannot be empty.",
            )
        nodes.add(src)
        nodes.add(dst)
        graph[src].append(dst)
        indegree[dst] += 1
        indegree.setdefault(src, 0)

    queue = deque(sorted(n for n in nodes if indegree[n] == 0))
    order: list[str] = []
    while queue:
        node = queue.popleft()
        order.append(node)
        for nxt in graph[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if len(order) != len(nodes):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Execution dependency DAG contains a cycle.",
        )
    return order


class TenantCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (5 failures in 30s -> HTTP 503)."""

    def __init__(self, threshold: int = 5, window_sec: float = 30.0) -> None:
        self.threshold = threshold
        self.window_sec = window_sec
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        dq = self._failures[tenant_id]
        cutoff = now - self.window_sec
        while dq and dq[0] < cutoff:
            dq.popleft()
        return dq

    def check(self, tenant_id: str) -> None:
        dq = self._prune(tenant_id, time.monotonic())
        if len(dq) >= self.threshold:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Circuit breaker open for tenant on R30-F80.",
            )

    def record_failure(self, tenant_id: str) -> None:
        now = time.monotonic()
        dq = self._prune(tenant_id, now)
        dq.append(now)

    def reset(self) -> None:
        self._failures.clear()


class TenantRateLimiter:
    """Per-tenant adaptive token-bucket rate limiter (HTTP 429)."""

    def __init__(self, capacity: float = 60.0, refill_per_sec: float = 2.0) -> None:
        self.capacity = capacity
        self.refill_per_sec = refill_per_sec
        self._state: dict[str, tuple[float, float]] = {}

    def consume(self, tenant_id: str, cost: float = 1.0) -> None:
        now = time.monotonic()
        tokens, last = self._state.get(tenant_id, (self.capacity, now))
        tokens = min(self.capacity, tokens + max(0.0, now - last) * self.refill_per_sec)
        if tokens < cost:
            self._state[tenant_id] = (tokens, now)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded for tenant on R30-F80.",
            )
        self._state[tenant_id] = (tokens - cost, now)

    def reset(self) -> None:
        self._state.clear()


BREAKER = TenantCircuitBreaker()
LIMITER = TenantRateLimiter()


def build_cloudevent(subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": f"ce-f80-{uuid.uuid4().hex}",
        "source": "/rj-gamma/api/v2/r30-f80/autonomous-nl-execution",
        "type": "ai.rjgamma.r30.f80.nl_execution.updated",
        "subject": subject,
        "time": _utc_now_iso(),
        "datacontenttype": "application/json",
        "data": data,
    }


class ExecutionStepSpec(BaseModel):
    action_type: str = Field(..., min_length=2, max_length=64)
    target_resource: str = Field(..., min_length=1, max_length=160)


class CreateNlExecutionPlanRequest(BaseModel):
    prompt_summary: str = Field(..., min_length=3, max_length=240)
    risk_tier: str = Field(default="low", max_length=32)
    hitl_approved: bool = Field(default=False)
    context_notes: str = Field(default="deck-context", max_length=1024)
    steps: list[ExecutionStepSpec] = Field(
        default_factory=lambda: [ExecutionStepSpec(action_type="patch_slide", target_resource="deck-1/slide-2")],
        min_length=1,
        max_length=25,
    )
    dependency_edges: list[list[str]] = Field(default_factory=list)


class UpdateNlExecutionPlanRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    status: str | None = Field(default=None, max_length=32)
    hitl_approved: bool | None = Field(default=None)


def _serialize_plan(plan: NlExecutionPlanF80, steps: list[NlExecutionStepF80]) -> dict[str, Any]:
    return {
        "id": plan.id,
        "tenant_id": plan.tenant_id,
        "idempotency_key": plan.idempotency_key,
        "prompt_summary": plan.prompt_summary,
        "risk_tier": plan.risk_tier,
        "hitl_approved": plan.hitl_approved,
        "step_count": plan.step_count,
        "encrypted_context_b64": plan.encrypted_context_b64,
        "status": plan.status,
        "version": plan.version,
        "payload_hash": plan.payload_hash,
        "audit_checksum": plan.audit_checksum,
        "created_by": plan.created_by,
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
        "steps": [
            {
                "id": s.id,
                "step_index": s.step_index,
                "action_type": s.action_type,
                "target_resource": s.target_resource,
                "step_status": s.step_status,
                "step_hmac": s.step_hmac,
                "created_at": s.created_at,
            }
            for s in steps
        ],
    }


class AutonomousNlExecutionService:
    """Async SQLModel service for R30-F80."""

    @staticmethod
    async def create(
        session: AsyncSession,
        *,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: CreateNlExecutionPlanRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        if req.risk_tier not in ALLOWED_RISK_TIERS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported risk_tier: {req.risk_tier}",
            )

        has_high_risk_step = False
        for step in req.steps:
            if step.action_type not in ALLOWED_ACTIONS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Unsupported action_type: {step.action_type}",
                )
            if step.action_type in HIGH_RISK_ACTIONS:
                has_high_risk_step = True

        if (req.risk_tier == "high" or has_high_risk_step) and not req.hitl_approved:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="High-risk or destructive/external NL execution plans require explicit HITL approval.",
            )

        validate_dag_acyclic(req.dependency_edges)

        existing = (
            await session.execute(
                select(NlExecutionPlanF80).where(
                    NlExecutionPlanF80.tenant_id == tenant_id,
                    NlExecutionPlanF80.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()

        payload_dict = req.model_dump()
        payload_hash = compute_sha256(payload_dict)

        if existing is not None:
            if not hmac.compare_digest(existing.payload_hash, payload_hash):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency-Key already used with a different payload.",
                )
            steps = (
                await session.execute(
                    select(NlExecutionStepF80)
                    .where(
                        NlExecutionStepF80.tenant_id == tenant_id,
                        NlExecutionStepF80.plan_id == existing.id,
                    )
                    .order_by(NlExecutionStepF80.step_index)
                )
            ).scalars().all()
            return _serialize_plan(existing, list(steps)), False

        now = _utc_now_iso()
        plan_id = f"f80-{uuid.uuid4().hex[:16]}"
        enc_ctx = encrypt_context_aes256_gcm(req.context_notes)
        audit_checksum = compute_hmac_sha256(f"{tenant_id}:{plan_id}:{payload_hash}:1")

        plan = NlExecutionPlanF80(
            id=plan_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            prompt_summary=req.prompt_summary,
            risk_tier=req.risk_tier,
            hitl_approved=req.hitl_approved,
            step_count=len(req.steps),
            encrypted_context_b64=enc_ctx,
            status="planned",
            version=1,
            payload_hash=payload_hash,
            audit_checksum=audit_checksum,
            created_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        session.add(plan)

        step_rows: list[NlExecutionStepF80] = []
        for idx, step in enumerate(req.steps):
            step_id = f"f80s-{uuid.uuid4().hex[:14]}"
            step_hmac = compute_hmac_sha256(f"{tenant_id}:{plan_id}:{idx}:{step.action_type}:{step.target_resource}")
            row = NlExecutionStepF80(
                id=step_id,
                tenant_id=tenant_id,
                plan_id=plan_id,
                step_index=idx,
                action_type=step.action_type,
                target_resource=step.target_resource,
                step_status="queued",
                step_hmac=step_hmac,
                created_at=now,
            )
            session.add(row)
            step_rows.append(row)

        await session.commit()
        return _serialize_plan(plan, step_rows), True

    @staticmethod
    async def list_items(session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        plans = (
            await session.execute(
                select(NlExecutionPlanF80)
                .where(NlExecutionPlanF80.tenant_id == tenant_id)
                .order_by(NlExecutionPlanF80.created_at.desc())
            )
        ).scalars().all()
        results: list[dict[str, Any]] = []
        for plan in plans:
            steps = (
                await session.execute(
                    select(NlExecutionStepF80)
                    .where(
                        NlExecutionStepF80.tenant_id == tenant_id,
                        NlExecutionStepF80.plan_id == plan.id,
                    )
                    .order_by(NlExecutionStepF80.step_index)
                )
            ).scalars().all()
            results.append(_serialize_plan(plan, list(steps)))
        return results

    @staticmethod
    async def get_item(session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        plan = (
            await session.execute(
                select(NlExecutionPlanF80).where(
                    NlExecutionPlanF80.tenant_id == tenant_id,
                    NlExecutionPlanF80.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if plan is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="NL execution plan not found.")
        steps = (
            await session.execute(
                select(NlExecutionStepF80)
                .where(
                    NlExecutionStepF80.tenant_id == tenant_id,
                    NlExecutionStepF80.plan_id == plan.id,
                )
                .order_by(NlExecutionStepF80.step_index)
            )
        ).scalars().all()
        return _serialize_plan(plan, list(steps))

    @staticmethod
    async def update_item(
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateNlExecutionPlanRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        plan = (
            await session.execute(
                select(NlExecutionPlanF80).where(
                    NlExecutionPlanF80.tenant_id == tenant_id,
                    NlExecutionPlanF80.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if plan is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="NL execution plan not found.")
        if plan.version != req.expected_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Optimistic lock conflict: expected version {req.expected_version}, found {plan.version}.",
            )
        if req.status is not None:
            if req.status not in ALLOWED_STATUSES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid status: {req.status}",
                )
            plan.status = req.status
        if req.hitl_approved is not None:
            plan.hitl_approved = req.hitl_approved

        plan.version += 1
        plan.updated_at = _utc_now_iso()
        plan.audit_checksum = compute_hmac_sha256(
            f"{tenant_id}:{plan.id}:{plan.payload_hash}:{plan.version}:{plan.status}"
        )
        session.add(plan)
        await session.commit()

        steps = (
            await session.execute(
                select(NlExecutionStepF80)
                .where(
                    NlExecutionStepF80.tenant_id == tenant_id,
                    NlExecutionStepF80.plan_id == plan.id,
                )
                .order_by(NlExecutionStepF80.step_index)
            )
        ).scalars().all()
        return _serialize_plan(plan, list(steps))

    @staticmethod
    async def delete_item(session: AsyncSession, *, tenant_id: str, item_id: str) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        plan = (
            await session.execute(
                select(NlExecutionPlanF80).where(
                    NlExecutionPlanF80.tenant_id == tenant_id,
                    NlExecutionPlanF80.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if plan is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="NL execution plan not found.")

        await session.execute(
            delete(NlExecutionStepF80).where(
                NlExecutionStepF80.tenant_id == tenant_id,
                NlExecutionStepF80.plan_id == item_id,
            )
        )
        await session.execute(
            delete(NlExecutionPlanF80).where(
                NlExecutionPlanF80.tenant_id == tenant_id,
                NlExecutionPlanF80.id == item_id,
            )
        )
        await session.commit()
        return {"deleted": True, "id": item_id}
