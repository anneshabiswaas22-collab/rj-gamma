"""Core production service for R30-F78 (Autonomous QBR & Board-Deck Refresher)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from models.sql.r30_f78_autonomous_qbr_refresher import (
    QbrAnomalyFlagF78,
    QbrRefreshRunF78,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.autonomous_qbr_refresher.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f78"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f78-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F78_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F78"
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_signature_hmac(
    tenant_id: str, idempotency_key: str, status: str, report_sha256: str
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{report_sha256}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_signature_hmac(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    report_sha256: str,
    expected: str,
) -> bool:
    computed = compute_signature_hmac(tenant_id, idempotency_key, status, report_sha256)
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
                status_code=503, detail="R30-F78 circuit breaker open for tenant"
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
            raise HTTPException(status_code=429, detail="R30-F78 rate limit exceeded")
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
            status_code=400, detail="Cyclic QBR refresh dependency DAG detected"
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


async def sse_event_generator(
    tenant_id: str,
    status_label: str = "ready",
) -> AsyncIterator[str]:
    """Yield a CloudEvents 1.0 payload formatted as a Server-Sent Event."""
    event = build_cloudevent(
        subject=tenant_id,
        data={"status": status_label, "feature": "R30-F78", "hitl_draft_only": True},
    )
    yield f"event: autonomous_qbr_refresher\ndata: {json.dumps(event)}\n\n"


def evaluate_metric_anomalies(
    metric_variances: dict[str, float],
    threshold_pct: float,
) -> list[dict[str, Any]]:
    """Identify metric variance spikes meeting or exceeding anomaly_threshold_pct."""
    flags: list[dict[str, Any]] = []
    for metric_name, variance_pct in sorted(metric_variances.items()):
        magnitude = abs(variance_pct)
        if magnitude >= threshold_pct:
            severity = "high" if magnitude >= threshold_pct * 1.5 else "medium"
            flags.append(
                {
                    "metric_name": metric_name,
                    "variance_pct": round(variance_pct, 4),
                    "severity": severity,
                    "cfo_highlighted": True,
                }
            )
    return flags


class CreateQbrRefreshRunRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=128)
    fiscal_quarter: str = Field(min_length=2, max_length=32)
    cron_schedule: str = Field(default="0 6 1 */3 *", min_length=1, max_length=64)
    hitl_draft_only: bool = True
    anomaly_threshold_pct: float = Field(default=15.0, gt=0.0, le=1000.0)
    metric_variances: dict[str, float] = Field(default_factory=dict)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateQbrRefreshRunRequest(BaseModel):
    expected_version: int = Field(ge=1)
    status: Literal["draft_ready", "cfo_review", "approved"] | None = None
    cron_schedule: str | None = Field(default=None, min_length=1, max_length=64)
    anomaly_threshold_pct: float | None = Field(default=None, gt=0.0, le=1000.0)


class AutonomousQbrRefresherService:
    """Async SQLModel service for R30-F78 Autonomous QBR & Board-Deck Refresher."""

    @staticmethod
    def _serialize(
        row: QbrRefreshRunF78,
        anomalies: list[QbrAnomalyFlagF78] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "deck_id": row.deck_id,
            "fiscal_quarter": row.fiscal_quarter,
            "cron_schedule": row.cron_schedule,
            "hitl_draft_only": row.hitl_draft_only,
            "anomaly_threshold_pct": row.anomaly_threshold_pct,
            "anomaly_count": row.anomaly_count,
            "status": row.status,
            "report_sha256": row.report_sha256,
            "signature_hmac": row.signature_hmac,
            "signature_valid": verify_signature_hmac(
                row.tenant_id,
                row.idempotency_key,
                row.status,
                row.report_sha256,
                row.signature_hmac,
            ),
            "idempotency_key": row.idempotency_key,
            "version": row.version,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if anomalies is not None:
            payload["anomalies"] = [
                {
                    "id": a.id,
                    "metric_name": a.metric_name,
                    "variance_pct": a.variance_pct,
                    "severity": a.severity,
                    "cfo_highlighted": a.cfo_highlighted,
                    "created_at": a.created_at,
                }
                for a in anomalies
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
        idempotency_key: str,
        req: CreateQbrRefreshRunRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)

        if not req.hitl_draft_only:
            raise HTTPException(
                status_code=400,
                detail="HITL safety policy requires hitl_draft_only=True on unapproved QBR refresh creation",
            )

        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(QbrRefreshRunF78).where(
                    QbrRefreshRunF78.tenant_id == tenant_id,
                    QbrRefreshRunF78.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            flags = list(
                (
                    await session.execute(
                        select(QbrAnomalyFlagF78).where(
                            QbrAnomalyFlagF78.tenant_id == tenant_id,
                            QbrAnomalyFlagF78.run_id == existing.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, anomalies=flags), False

        detected = evaluate_metric_anomalies(
            req.metric_variances, req.anomaly_threshold_pct
        )
        anomaly_count = len(detected)
        status = "cfo_review" if anomaly_count > 0 else "draft_ready"

        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "fiscal_quarter": req.fiscal_quarter,
                "cron_schedule": req.cron_schedule,
                "hitl_draft_only": req.hitl_draft_only,
                "anomaly_threshold_pct": req.anomaly_threshold_pct,
                "anomaly_count": anomaly_count,
                "anomalies": detected,
            },
            sort_keys=True,
        )
        report_sha256 = hashlib.sha256(canonical.encode()).hexdigest()
        signature_hmac = compute_signature_hmac(
            tenant_id, idempotency_key, status, report_sha256
        )
        now_iso = datetime.now(UTC).isoformat()
        run_id = f"qbr-{uuid.uuid4().hex[:12]}"

        row = QbrRefreshRunF78(
            id=run_id,
            tenant_id=tenant_id,
            deck_id=req.deck_id,
            fiscal_quarter=req.fiscal_quarter,
            cron_schedule=req.cron_schedule,
            hitl_draft_only=req.hitl_draft_only,
            anomaly_threshold_pct=req.anomaly_threshold_pct,
            anomaly_count=anomaly_count,
            status=status,
            report_sha256=report_sha256,
            signature_hmac=signature_hmac,
            idempotency_key=idempotency_key,
            version=1,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        flag_rows: list[QbrAnomalyFlagF78] = []
        for item in detected:
            flag_row = QbrAnomalyFlagF78(
                id=f"qan-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                run_id=run_id,
                metric_name=item["metric_name"],
                variance_pct=item["variance_pct"],
                severity=item["severity"],
                cfo_highlighted=item["cfo_highlighted"],
                created_at=now_iso,
            )
            session.add(flag_row)
            flag_rows.append(flag_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=run_id,
            data={
                "tenant_id": tenant_id,
                "deck_id": req.deck_id,
                "fiscal_quarter": req.fiscal_quarter,
                "anomaly_count": anomaly_count,
                "status": status,
            },
        )
        return cls._serialize(row, anomalies=flag_rows, event=event), True

    @classmethod
    async def list_items(
        cls, session: AsyncSession, *, tenant_id: str
    ) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(QbrRefreshRunF78)
                    .where(QbrRefreshRunF78.tenant_id == tenant_id)
                    .order_by(QbrRefreshRunF78.created_at.desc())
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
                select(QbrRefreshRunF78).where(
                    QbrRefreshRunF78.tenant_id == tenant_id,
                    QbrRefreshRunF78.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="QBR refresh run not found")
        flags = list(
            (
                await session.execute(
                    select(QbrAnomalyFlagF78).where(
                        QbrAnomalyFlagF78.tenant_id == tenant_id,
                        QbrAnomalyFlagF78.run_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, anomalies=flags)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateQbrRefreshRunRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(QbrRefreshRunF78).where(
                    QbrRefreshRunF78.tenant_id == tenant_id,
                    QbrRefreshRunF78.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="QBR refresh run not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )
        if req.status is not None:
            row.status = req.status
        if req.cron_schedule is not None:
            row.cron_schedule = req.cron_schedule
        if req.anomaly_threshold_pct is not None:
            row.anomaly_threshold_pct = req.anomaly_threshold_pct

        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "fiscal_quarter": row.fiscal_quarter,
                "cron_schedule": row.cron_schedule,
                "hitl_draft_only": row.hitl_draft_only,
                "anomaly_threshold_pct": row.anomaly_threshold_pct,
                "anomaly_count": row.anomaly_count,
                "status": row.status,
            },
            sort_keys=True,
        )
        row.report_sha256 = hashlib.sha256(canonical.encode()).hexdigest()
        row.signature_hmac = compute_signature_hmac(
            row.tenant_id, row.idempotency_key, row.status, row.report_sha256
        )
        row.version += 1
        row.updated_at = datetime.now(UTC).isoformat()
        await session.commit()
        await session.refresh(row)
        flags = list(
            (
                await session.execute(
                    select(QbrAnomalyFlagF78).where(
                        QbrAnomalyFlagF78.tenant_id == tenant_id,
                        QbrAnomalyFlagF78.run_id == row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, anomalies=flags)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(QbrRefreshRunF78).where(
                    QbrRefreshRunF78.tenant_id == tenant_id,
                    QbrRefreshRunF78.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="QBR refresh run not found")
        await session.execute(
            delete(QbrAnomalyFlagF78).where(
                QbrAnomalyFlagF78.tenant_id == tenant_id,
                QbrAnomalyFlagF78.run_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
