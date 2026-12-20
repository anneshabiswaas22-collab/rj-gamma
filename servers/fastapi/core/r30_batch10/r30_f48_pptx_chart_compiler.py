"""Core production service for R30-F48 (Native Editable PPTX <c:chart> XML Compiler)."""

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
from xml.sax.saxutils import escape as xml_escape

from fastapi import HTTPException
from models.sql.r30_f48_pptx_chart_compiler import (
    PptxChartCompileF48,
    PptxChartSeriesF48,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.native_editable_pptx_chart_xml_compiler.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f48"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f48-signing-secret"

ChartType = Literal["bar", "line", "pie", "scatter", "radar", "mekko"]

NATIVE_OOXML_CHART_TAGS: dict[str, str] = {
    "bar": "c:barChart",
    "line": "c:lineChart",
    "pie": "c:pieChart",
    "scatter": "c:scatterChart",
}
SVG_FALLBACK_TYPES = frozenset({"radar", "mekko"})


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F48_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F48"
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
            raise HTTPException(status_code=503, detail="R30-F48 circuit breaker open for tenant")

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
            raise HTTPException(status_code=429, detail="R30-F48 rate limit exceeded")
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
        raise HTTPException(status_code=400, detail="Cyclic chart dependency graph detected")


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


def _esc(text: str) -> str:
    return xml_escape(text, {'"': "&quot;", "'": "&apos;"})


class ChartSeriesSpec(BaseModel):
    series_name: str = Field(min_length=1, max_length=128)
    categories: list[str] = Field(default_factory=list)
    values: list[float] = Field(default_factory=list)


class CreatePptxChartCompileRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    slide_id: str = Field(min_length=1, max_length=64)
    chart_type: ChartType = "bar"
    title: str = Field(default="", max_length=200)
    series: list[ChartSeriesSpec] = Field(default_factory=list)
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdatePptxChartCompileRequest(BaseModel):
    expected_version: int = Field(ge=1)
    chart_type: ChartType | None = None
    series: list[ChartSeriesSpec] | None = None
    status: Literal["compiled", "fallback_svg", "archived"] | None = None


def _compile_chart_artifact(
    chart_type: ChartType, title: str, series: list[ChartSeriesSpec]
) -> tuple[bool, bool, str, str, str]:
    """Compile native OOXML <c:chartSpace> XML or graceful <svg> fallback.

    Returns (native_ooxml_editable, svg_fallback_used, xml_snippet, chart_xml_sha256, embedded_xlsx_sha256).
    """
    workbook_payload = json.dumps(
        {
            "chart_type": chart_type,
            "sheets": [
                {
                    "name": s.series_name,
                    "categories": s.categories,
                    "values": s.values,
                }
                for s in series
            ],
        },
        sort_keys=True,
    )
    embedded_xlsx_sha256 = hashlib.sha256(workbook_payload.encode()).hexdigest()

    if chart_type in NATIVE_OOXML_CHART_TAGS:
        tag = NATIVE_OOXML_CHART_TAGS[chart_type]
        ser_blocks: list[str] = []
        for idx, s in enumerate(series):
            safe_name = _esc(s.series_name)
            cat_pts = "".join(
                f'<c:pt idx="{i}"><c:v>{_esc(cat)}</c:v></c:pt>'
                for i, cat in enumerate(s.categories)
            )
            val_pts = "".join(
                f'<c:pt idx="{i}"><c:v>{val}</c:v></c:pt>' for i, val in enumerate(s.values)
            )
            ser_blocks.append(
                f"<c:ser>"
                f'<c:idx val="{idx}"/>'
                f'<c:order val="{idx}"/>'
                f"<c:tx><c:v>{safe_name}</c:v></c:tx>"
                f"<c:cat><c:strLit>"
                f'<c:ptCount val="{len(s.categories)}"/>{cat_pts}'
                f"</c:strLit></c:cat>"
                f"<c:val><c:numLit>"
                f'<c:ptCount val="{len(s.values)}"/>{val_pts}'
                f"</c:numLit></c:val>"
                f"</c:ser>"
            )
        safe_title = _esc(title or f"{chart_type.title()} Chart")
        xml_snippet = (
            '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            "<c:chart>"
            f"<c:title><c:tx><c:rich><a:p><a:r><a:t>{safe_title}</a:t></a:r></a:p></c:rich></c:tx></c:title>"
            f"<c:plotArea><{tag}>{''.join(ser_blocks)}</{tag}></c:plotArea>"
            "</c:chart>"
            "</c:chartSpace>"
        )
        chart_xml_sha256 = hashlib.sha256(xml_snippet.encode()).hexdigest()
        return True, False, xml_snippet, chart_xml_sha256, embedded_xlsx_sha256

    # Graceful SVG fallback for complex radar / mekko charts.
    safe_title = _esc(title or f"{chart_type.title()} Chart")
    labels = "".join(
        f'<text x="16" y="{44 + i * 20}">{_esc(s.series_name)} ({len(s.values)} pts)</text>'
        for i, s in enumerate(series)
    )
    svg_snippet = (
        f'<svg xmlns="http://www.w3.org/2000/svg" data-chart-type="{_esc(chart_type)}" '
        f'width="640" height="360" role="img" aria-label="{safe_title}">'
        f"<title>{safe_title}</title>"
        f'<rect width="640" height="360" fill="#ffffff"/>'
        f'<text x="16" y="24">{safe_title}</text>'
        f"{labels}"
        f"</svg>"
    )
    chart_xml_sha256 = hashlib.sha256(svg_snippet.encode()).hexdigest()
    return False, True, svg_snippet, chart_xml_sha256, embedded_xlsx_sha256


class PptxChartCompilerService:
    """Async SQLModel service for R30-F48 native editable PPTX <c:chart> XML compilation."""

    @staticmethod
    def _serialize(
        row: PptxChartCompileF48,
        series_rows: list[PptxChartSeriesF48] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "slide_id": row.slide_id,
            "chart_type": row.chart_type,
            "native_ooxml_editable": row.native_ooxml_editable,
            "svg_fallback_used": row.svg_fallback_used,
            "chart_xml_sha256": row.chart_xml_sha256,
            "embedded_xlsx_sha256": row.embedded_xlsx_sha256,
            "compiled_xml_snippet": row.compiled_xml_snippet,
            "status": row.status,
            "version": row.version,
            "payload_hash": row.payload_hash,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_hmac_checksum(
                row.tenant_id, row.idempotency_key, row.status, row.payload_hash, row.audit_checksum
            ),
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if series_rows is not None:
            payload["series"] = [
                {
                    "id": s.id,
                    "series_name": s.series_name,
                    "categories": json.loads(s.categories_json),
                    "values": json.loads(s.values_json),
                }
                for s in series_rows
            ]
        if event is not None:
            payload["cloudevent"] = event
        return payload

    @classmethod
    async def _load_series(
        cls, session: AsyncSession, tenant_id: str, compile_id: str
    ) -> list[PptxChartSeriesF48]:
        return list(
            (
                await session.execute(
                    select(PptxChartSeriesF48).where(
                        PptxChartSeriesF48.tenant_id == tenant_id,
                        PptxChartSeriesF48.compile_id == compile_id,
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
        req: CreatePptxChartCompileRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(PptxChartCompileF48).where(
                    PptxChartCompileF48.tenant_id == tenant_id,
                    PptxChartCompileF48.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            series_rows = await cls._load_series(session, tenant_id, existing.id)
            return cls._serialize(existing, series_rows=series_rows), False

        native_editable, svg_fallback, snippet, chart_sha, xlsx_sha = _compile_chart_artifact(
            req.chart_type, req.title, req.series
        )
        status = "fallback_svg" if svg_fallback else "compiled"
        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "slide_id": req.slide_id,
                "chart_type": req.chart_type,
                "chart_xml_sha256": chart_sha,
                "embedded_xlsx_sha256": xlsx_sha,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        cid = f"cht-{uuid.uuid4().hex[:12]}"

        row = PptxChartCompileF48(
            id=cid,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            slide_id=req.slide_id,
            chart_type=req.chart_type,
            native_ooxml_editable=native_editable,
            svg_fallback_used=svg_fallback,
            chart_xml_sha256=chart_sha,
            embedded_xlsx_sha256=xlsx_sha,
            compiled_xml_snippet=snippet,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        series_rows: list[PptxChartSeriesF48] = []
        for s in req.series:
            sr = PptxChartSeriesF48(
                id=f"ser-{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                compile_id=cid,
                series_name=s.series_name,
                categories_json=json.dumps(s.categories),
                values_json=json.dumps(s.values),
                created_at=now_iso,
            )
            series_rows.append(sr)
            session.add(sr)

        session.add(row)
        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=cid,
            data={
                "id": cid,
                "deck_id": row.deck_id,
                "chart_type": row.chart_type,
                "native_ooxml_editable": native_editable,
                "svg_fallback_used": svg_fallback,
            },
        )
        return cls._serialize(row, series_rows=series_rows, event=event), True

    @classmethod
    async def list_items(cls, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = (
            (
                await session.execute(
                    select(PptxChartCompileF48).where(PptxChartCompileF48.tenant_id == tenant_id)
                )
            )
            .scalars()
            .all()
        )
        results: list[dict[str, Any]] = []
        for r in rows:
            series_rows = await cls._load_series(session, tenant_id, r.id)
            results.append(cls._serialize(r, series_rows=series_rows))
        return results

    @classmethod
    async def get_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(PptxChartCompileF48).where(
                    PptxChartCompileF48.tenant_id == tenant_id,
                    PptxChartCompileF48.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="PPTX chart compilation not found")
        series_rows = await cls._load_series(session, tenant_id, row.id)
        return cls._serialize(row, series_rows=series_rows)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdatePptxChartCompileRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(PptxChartCompileF48).where(
                    PptxChartCompileF48.tenant_id == tenant_id,
                    PptxChartCompileF48.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="PPTX chart compilation not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Optimistic lock conflict: expected version {req.expected_version}, "
                    f"got {row.version}"
                ),
            )

        now_iso = datetime.now(UTC).isoformat()
        existing_series = await cls._load_series(session, tenant_id, row.id)
        series_specs = (
            req.series
            if req.series is not None
            else [
                ChartSeriesSpec(
                    series_name=s.series_name,
                    categories=json.loads(s.categories_json),
                    values=json.loads(s.values_json),
                )
                for s in existing_series
            ]
        )

        if req.chart_type is not None or req.series is not None:
            new_chart_type: ChartType = req.chart_type or row.chart_type  # type: ignore[assignment]
            native_editable, svg_fallback, snippet, chart_sha, xlsx_sha = _compile_chart_artifact(
                new_chart_type, "", series_specs
            )
            row.chart_type = new_chart_type
            row.native_ooxml_editable = native_editable
            row.svg_fallback_used = svg_fallback
            row.compiled_xml_snippet = snippet
            row.chart_xml_sha256 = chart_sha
            row.embedded_xlsx_sha256 = xlsx_sha
            canonical = json.dumps(
                {
                    "deck_id": row.deck_id,
                    "slide_id": row.slide_id,
                    "chart_type": row.chart_type,
                    "chart_xml_sha256": chart_sha,
                    "embedded_xlsx_sha256": xlsx_sha,
                },
                sort_keys=True,
            )
            row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()

        if req.series is not None:
            await session.execute(
                delete(PptxChartSeriesF48).where(
                    PptxChartSeriesF48.tenant_id == tenant_id,
                    PptxChartSeriesF48.compile_id == item_id,
                )
            )
            existing_series = []
            for s in req.series:
                sr = PptxChartSeriesF48(
                    id=f"ser-{uuid.uuid4().hex[:12]}",
                    tenant_id=tenant_id,
                    compile_id=item_id,
                    series_name=s.series_name,
                    categories_json=json.dumps(s.categories),
                    values_json=json.dumps(s.values),
                    created_at=now_iso,
                )
                existing_series.append(sr)
                session.add(sr)

        if req.status is not None:
            row.status = req.status
        elif req.chart_type is not None:
            row.status = "fallback_svg" if row.svg_fallback_used else "compiled"

        row.version += 1
        row.updated_at = now_iso
        row.audit_checksum = compute_hmac_checksum(
            tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        event = build_cloudevent(
            subject=row.id,
            data={"id": row.id, "version": row.version, "status": row.status},
        )
        return cls._serialize(row, series_rows=existing_series, event=event)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(PptxChartCompileF48).where(
                    PptxChartCompileF48.tenant_id == tenant_id,
                    PptxChartCompileF48.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="PPTX chart compilation not found")
        await session.execute(
            delete(PptxChartSeriesF48).where(
                PptxChartSeriesF48.tenant_id == tenant_id,
                PptxChartSeriesF48.compile_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id, "cascade_deleted_series": True}
