"""Core production service for R30-F63 (Financial Waterfall, Mekko & Excel-to-Slide)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal
from xml.sax.saxutils import escape

from fastapi import HTTPException
from models.sql.r30_f63_financial_waterfall_mekko import (
    FinancialChartModelF63,
    VarianceCalloutItemF63,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.financial_waterfall_mekko_excel_to_slide.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f63"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f63-signing-secret"


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F63_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Missing production signing secret for R30-F63",
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_integrity_hmac(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    source_workbook_sha256: str,
    series_payload_json: str,
) -> str:
    payload_digest = hashlib.sha256(series_payload_json.encode()).hexdigest()
    msg = f"{tenant_id}|{idempotency_key}|{status}|{source_workbook_sha256}|{payload_digest}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_integrity_hmac(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    source_workbook_sha256: str,
    series_payload_json: str,
    expected: str,
) -> bool:
    computed = compute_integrity_hmac(
        tenant_id, idempotency_key, status, source_workbook_sha256, series_payload_json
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
            raise HTTPException(
                status_code=503,
                detail="R30-F63 circuit breaker open for tenant",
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
            raise HTTPException(status_code=429, detail="R30-F63 rate limit exceeded")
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
            detail="Cyclic formula dependency DAG detected",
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


class SeriesPoint(BaseModel):
    label: str = Field(min_length=1, max_length=128)
    value: float
    category: str | None = Field(default=None, max_length=64)
    weight: float | None = Field(default=None)


class CreateFinancialChartRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    slide_index: int = Field(default=1, ge=1, le=500)
    chart_type: Literal["waterfall", "marimekko", "bridge_cagr"] = "waterfall"
    currency_code: str = Field(default="USD", min_length=3, max_length=8)
    source_workbook_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    series: list[SeriesPoint] = Field(default_factory=list)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateFinancialChartRequest(BaseModel):
    expected_version: int = Field(ge=1)
    series: list[SeriesPoint] | None = None
    currency_code: str | None = Field(default=None, min_length=3, max_length=8)
    status: Literal["compiled", "draft", "archived"] | None = None
    dependency_nodes: list[str] | None = None
    dependency_edges: list[tuple[str, str]] | None = None


def _compute_chart_math(
    chart_type: str,
    currency_code: str,
    series: list[SeriesPoint],
) -> tuple[float, list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministic waterfall/Mekko/CAGR bridge math and variance callouts."""
    if not series:
        raise HTTPException(status_code=400, detail="Series must not be empty")

    for point in series:
        if not math.isfinite(point.value):
            raise HTTPException(
                status_code=400,
                detail=f"Non-finite value detected for series point '{point.label}'",
            )
        if point.weight is not None and (not math.isfinite(point.weight) or point.weight < 0):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid weight detected for series point '{point.label}'",
            )

    computed_series: list[dict[str, Any]] = []
    callouts: list[dict[str, Any]] = []

    if chart_type == "marimekko":
        total = round(sum(p.value for p in series), 6)
        if not math.isfinite(total):
            raise HTTPException(status_code=400, detail="Computed Marimekko total is non-finite")
        weight_sum = sum((p.weight if p.weight is not None else abs(p.value)) for p in series)
        for p in series:
            share_pct = round((p.value / total) * 100.0, 2) if total != 0 else 0.0
            raw_w = p.weight if p.weight is not None else abs(p.value)
            width_pct = round((raw_w / weight_sum) * 100.0, 2) if weight_sum != 0 else 0.0
            direction = "favorable" if p.value > 0 else ("unfavorable" if p.value < 0 else "neutral")
            computed_series.append(
                {
                    "label": p.label,
                    "value": round(p.value, 6),
                    "category": p.category or "segment",
                    "share_pct": share_pct,
                    "width_pct": width_pct,
                }
            )
            callouts.append(
                {
                    "label": p.label,
                    "delta_amount": round(p.value, 6),
                    "delta_pct": share_pct,
                    "direction": direction,
                    "callout_text": (
                        f"{p.label}: {p.value:,.2f} {currency_code} "
                        f"({share_pct:.2f}% share, {width_pct:.2f}% width)"
                    ),
                }
            )
        return total, computed_series, callouts

    # waterfall or bridge_cagr: cumulative bridge calculation
    running = 0.0
    baseline = series[0].value
    for idx, p in enumerate(series):
        start = running
        running = round(running + p.value, 6)
        if not math.isfinite(running):
            raise HTTPException(status_code=400, detail="Cumulative bridge total is non-finite")
        if idx == 0:
            delta_pct = 0.0
        elif baseline != 0:
            delta_pct = round((p.value / abs(baseline)) * 100.0, 2)
        else:
            delta_pct = 0.0
        direction = "favorable" if p.value > 0 else ("unfavorable" if p.value < 0 else "neutral")
        computed_series.append(
            {
                "label": p.label,
                "value": round(p.value, 6),
                "category": p.category or ("base" if idx == 0 else "step"),
                "start": round(start, 6),
                "end": running,
                "delta_pct": delta_pct,
            }
        )
        sign = "+" if p.value > 0 else ""
        callouts.append(
            {
                "label": p.label,
                "delta_amount": round(p.value, 6),
                "delta_pct": delta_pct,
                "direction": direction,
                "callout_text": (
                    f"{p.label}: {sign}{p.value:,.2f} {currency_code} "
                    f"({sign}{delta_pct:.2f}% vs base; cumulative {running:,.2f} {currency_code})"
                ),
            }
        )
    return running, computed_series, callouts


def compile_ooxml_chart_snippet(
    chart_type: str,
    currency_code: str,
    computed_series: list[dict[str, Any]],
    total_value: float,
) -> str:
    """Compile a native OpenXML <c:chart> snippet for PowerPoint Excel-to-Slide embedding."""
    chart_tag = "c:barChart" if chart_type in ("waterfall", "bridge_cagr") else "c:bar3DChart"
    cat_pts = "".join(
        f'<c:pt idx="{i}"><c:v>{escape(str(item["label"]))}</c:v></c:pt>'
        for i, item in enumerate(computed_series)
    )
    val_pts = "".join(
        f'<c:pt idx="{i}"><c:v>{item["value"]}</c:v></c:pt>'
        for i, item in enumerate(computed_series)
    )
    count = len(computed_series)
    return (
        f'<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
        f'data-chart-type="{escape(chart_type)}" data-currency="{escape(currency_code)}" '
        f'data-total="{total_value}">'
        f"<c:plotArea><{chart_tag}><c:ser><c:idx val=\"0\"/><c:order val=\"0\"/>"
        f"<c:tx><c:v>{escape(chart_type.upper())} ({escape(currency_code)})</c:v></c:tx>"
        f'<c:cat><c:strLit><c:ptCount val="{count}"/>{cat_pts}</c:strLit></c:cat>'
        f'<c:val><c:numLit><c:formatCode>{escape(currency_code)} #,##0.00</c:formatCode>'
        f'<c:ptCount val="{count}"/>{val_pts}</c:numLit></c:val>'
        f"</c:ser></{chart_tag}></c:plotArea></c:chart>"
    )


class FinancialWaterfallMekkoService:
    """Async SQLModel service for R30-F63 Financial Waterfall, Mekko & Excel-to-Slide."""

    @staticmethod
    def _serialize_callout(c: VarianceCalloutItemF63) -> dict[str, Any]:
        return {
            "id": c.id,
            "chart_model_id": c.chart_model_id,
            "tenant_id": c.tenant_id,
            "label": c.label,
            "delta_amount": c.delta_amount,
            "delta_pct": c.delta_pct,
            "direction": c.direction,
            "callout_text": c.callout_text,
            "created_at": c.created_at,
        }

    @classmethod
    def _serialize(
        cls,
        row: FinancialChartModelF63,
        callouts: list[VarianceCalloutItemF63] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "deck_id": row.deck_id,
            "slide_index": row.slide_index,
            "chart_type": row.chart_type,
            "currency_code": row.currency_code,
            "source_workbook_sha256": row.source_workbook_sha256,
            "series": json.loads(row.series_payload_json) if row.series_payload_json else [],
            "series_payload_json": row.series_payload_json,
            "computed_total_value": row.computed_total_value,
            "chart_xml_snippet": row.chart_xml_snippet,
            "dependency_graph": json.loads(row.dependency_graph_json) if row.dependency_graph_json else {},
            "dependency_graph_json": row.dependency_graph_json,
            "integrity_hmac": row.integrity_hmac,
            "hmac_valid": verify_integrity_hmac(
                row.tenant_id,
                row.idempotency_key,
                row.status,
                row.source_workbook_sha256,
                row.series_payload_json,
                row.integrity_hmac,
            ),
            "status": row.status,
            "version": row.version,
            "idempotency_key": row.idempotency_key,
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if callouts is not None:
            payload["variance_callouts"] = [cls._serialize_callout(c) for c in callouts]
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
        req: CreateFinancialChartRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(FinancialChartModelF63).where(
                    FinancialChartModelF63.tenant_id == tenant_id,
                    FinancialChartModelF63.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            callouts = (
                await session.execute(
                    select(VarianceCalloutItemF63).where(
                        VarianceCalloutItemF63.tenant_id == tenant_id,
                        VarianceCalloutItemF63.chart_model_id == existing.id,
                    )
                )
            ).scalars().all()
            return cls._serialize(existing, callouts=list(callouts)), False

        currency = req.currency_code.upper()
        total_value, computed_series, callout_specs = _compute_chart_math(
            req.chart_type, currency, req.series
        )
        series_json = json.dumps(computed_series, sort_keys=True)
        workbook_sha = req.source_workbook_sha256 or hashlib.sha256(series_json.encode()).hexdigest()
        dep_graph_json = json.dumps(
            {
                "nodes": req.dependency_nodes,
                "edges": [list(e) for e in req.dependency_edges],
            },
            sort_keys=True,
        )
        chart_xml = compile_ooxml_chart_snippet(req.chart_type, currency, computed_series, total_value)
        status = "compiled"
        integrity = compute_integrity_hmac(tenant_id, idempotency_key, status, workbook_sha, series_json)
        now_iso = datetime.now(UTC).isoformat()
        model_id = f"fcm-{uuid.uuid4().hex[:12]}"

        row = FinancialChartModelF63(
            id=model_id,
            tenant_id=tenant_id,
            deck_id=req.deck_id,
            slide_index=req.slide_index,
            chart_type=req.chart_type,
            currency_code=currency,
            source_workbook_sha256=workbook_sha,
            series_payload_json=series_json,
            computed_total_value=total_value,
            chart_xml_snippet=chart_xml,
            dependency_graph_json=dep_graph_json,
            integrity_hmac=integrity,
            status=status,
            version=1,
            idempotency_key=idempotency_key,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        callout_rows: list[VarianceCalloutItemF63] = []
        for spec in callout_specs:
            c_row = VarianceCalloutItemF63(
                id=f"var-{uuid.uuid4().hex[:12]}",
                chart_model_id=model_id,
                tenant_id=tenant_id,
                label=spec["label"],
                delta_amount=spec["delta_amount"],
                delta_pct=spec["delta_pct"],
                direction=spec["direction"],
                callout_text=spec["callout_text"],
                created_at=now_iso,
            )
            session.add(c_row)
            callout_rows.append(c_row)

        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=model_id,
            data={
                "id": model_id,
                "chart_type": row.chart_type,
                "currency_code": row.currency_code,
                "computed_total_value": row.computed_total_value,
                "callout_count": len(callout_rows),
            },
        )
        return cls._serialize(row, callouts=callout_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            await session.execute(
                select(FinancialChartModelF63).where(FinancialChartModelF63.tenant_id == tenant_id)
            )
        ).scalars().all()
        callouts_all = (
            await session.execute(
                select(VarianceCalloutItemF63).where(VarianceCalloutItemF63.tenant_id == tenant_id)
            )
        ).scalars().all()
        by_model: dict[str, list[VarianceCalloutItemF63]] = defaultdict(list)
        for c in callouts_all:
            by_model[c.chart_model_id].append(c)
        return [cls._serialize(r, callouts=by_model.get(r.id, [])) for r in rows]

    @classmethod
    async def get_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(FinancialChartModelF63).where(
                    FinancialChartModelF63.tenant_id == tenant_id,
                    FinancialChartModelF63.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Financial chart model not found")
        callouts = (
            await session.execute(
                select(VarianceCalloutItemF63).where(
                    VarianceCalloutItemF63.tenant_id == tenant_id,
                    VarianceCalloutItemF63.chart_model_id == item_id,
                )
            )
        ).scalars().all()
        return cls._serialize(row, callouts=list(callouts))

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateFinancialChartRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes is not None or req.dependency_edges is not None:
            validate_dag_acyclic(req.dependency_nodes or [], req.dependency_edges or [])

        row = (
            await session.execute(
                select(FinancialChartModelF63).where(
                    FinancialChartModelF63.tenant_id == tenant_id,
                    FinancialChartModelF63.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Financial chart model not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock conflict: expected version {req.expected_version}, "
                    f"got {row.version}"
                ),
            )

        if req.currency_code is not None:
            row.currency_code = req.currency_code.upper()
        if req.status is not None:
            row.status = req.status
        if req.dependency_nodes is not None or req.dependency_edges is not None:
            row.dependency_graph_json = json.dumps(
                {
                    "nodes": req.dependency_nodes or [],
                    "edges": [list(e) for e in (req.dependency_edges or [])],
                },
                sort_keys=True,
            )

        now_iso = datetime.now(UTC).isoformat()
        callout_rows: list[VarianceCalloutItemF63]
        if req.series is not None:
            total_value, computed_series, callout_specs = _compute_chart_math(
                row.chart_type, row.currency_code, req.series
            )
            row.series_payload_json = json.dumps(computed_series, sort_keys=True)
            row.computed_total_value = total_value
            row.source_workbook_sha256 = hashlib.sha256(
                row.series_payload_json.encode()
            ).hexdigest()
            row.chart_xml_snippet = compile_ooxml_chart_snippet(
                row.chart_type, row.currency_code, computed_series, total_value
            )
            await session.execute(
                delete(VarianceCalloutItemF63).where(
                    VarianceCalloutItemF63.tenant_id == tenant_id,
                    VarianceCalloutItemF63.chart_model_id == item_id,
                )
            )
            callout_rows = []
            for spec in callout_specs:
                c_row = VarianceCalloutItemF63(
                    id=f"var-{uuid.uuid4().hex[:12]}",
                    chart_model_id=item_id,
                    tenant_id=tenant_id,
                    label=spec["label"],
                    delta_amount=spec["delta_amount"],
                    delta_pct=spec["delta_pct"],
                    direction=spec["direction"],
                    callout_text=spec["callout_text"],
                    created_at=now_iso,
                )
                session.add(c_row)
                callout_rows.append(c_row)
        else:
            callout_rows = list(
                (
                    await session.execute(
                        select(VarianceCalloutItemF63).where(
                            VarianceCalloutItemF63.tenant_id == tenant_id,
                            VarianceCalloutItemF63.chart_model_id == item_id,
                        )
                    )
                ).scalars().all()
            )

        row.version += 1
        row.updated_at = now_iso
        row.integrity_hmac = compute_integrity_hmac(
            tenant_id,
            row.idempotency_key,
            row.status,
            row.source_workbook_sha256,
            row.series_payload_json,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        event = build_cloudevent(
            subject=row.id,
            data={
                "id": row.id,
                "version": row.version,
                "status": row.status,
                "computed_total_value": row.computed_total_value,
            },
        )
        return cls._serialize(row, callouts=callout_rows, event=event)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(FinancialChartModelF63).where(
                    FinancialChartModelF63.tenant_id == tenant_id,
                    FinancialChartModelF63.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Financial chart model not found")
        await session.execute(
            delete(VarianceCalloutItemF63).where(
                VarianceCalloutItemF63.tenant_id == tenant_id,
                VarianceCalloutItemF63.chart_model_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_callouts": True}
