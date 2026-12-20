"""Layer 2 core domain service for R30-F23 (R37 Embedded Analytics & Executive Dashboards).

Implements:
- Kahn's topological sort DAG validation over dashboard widget dependencies
  (rejects cycles with HTTP 400 `R30_DAG_CYCLE_DETECTED`).
- HMAC-SHA256 signed scoped embed token minting and constant-time verification.
- Tenant-isolated KPI aggregation across dashboard widgets.
- Sub-80ms P95 render-plan SLA tracking.
- Idempotent creation, optimistic locking, tamper-evident HMAC audit checksums, and CloudEvents 1.0.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f23_exec_dashboards import (
    RjGammaDashboardWidgetF23,
    RjGammaExecDashboardF23,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

EVENT_TYPE = "com.atelier.r30.r37_embedded_analytics_executive_dashboards.v1"
SCHEMA_VERSION = "contracts.analytics.embed.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r37-embedded-analytics-executive-dashboards"

RENDER_PLAN_SLA_MS = 80.0

DashboardStatus = Literal["ACTIVE", "DRAFT", "ARCHIVED", "DELETED"]
WidgetMetricType = Literal[
    "revenue_mrr",
    "active_seats",
    "deck_velocity",
    "conversion_rate",
    "retention_nrr",
    "latency_p95_ms",
    "custom_kpi",
]

F23_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F23_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)


class F23DomainError(Exception):
    """Structured domain error for R30-F23."""

    def __init__(
        self,
        http_status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.details = details or {}


class DashboardWidgetSpec(BaseModel):
    """Validated widget node definition for a dashboard DAG."""

    model_config = ConfigDict(extra="forbid")

    widget_key: str = Field(min_length=1, max_length=128)
    metric_type: WidgetMetricType = "custom_kpi"
    depends_on: list[str] = Field(default_factory=list, max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)


class DashboardCreateRequest(BaseModel):
    """Validated request body for creating an executive dashboard."""

    model_config = ConfigDict(extra="forbid")

    dashboard_name: str = Field(min_length=1, max_length=200)
    widgets: list[DashboardWidgetSpec] = Field(default_factory=list, max_length=128)
    description: str = Field(default="", max_length=1000)
    refresh_interval_seconds: int = Field(default=60, ge=5, le=86_400)
    metadata: dict[str, Any] = Field(default_factory=dict)


class DashboardPatchRequest(BaseModel):
    """Validated request body for optimistic-locked dashboard updates."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    dashboard_name: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["ACTIVE", "DRAFT", "ARCHIVED"] | None = None
    description: str | None = Field(default=None, max_length=1000)
    refresh_interval_seconds: int | None = Field(default=None, ge=5, le=86_400)
    widgets: list[DashboardWidgetSpec] | None = Field(default=None, max_length=128)
    metadata: dict[str, Any] | None = None


class EmbedTokenMintRequest(BaseModel):
    """Validated request body for minting a scoped HMAC-SHA256 embed token."""

    model_config = ConfigDict(extra="forbid")

    scopes: list[str] = Field(default_factory=lambda: ["dashboard:read", "kpi:read"], min_length=1, max_length=16)
    ttl_seconds: int = Field(default=900, ge=60, le=86_400)
    allowed_origins: list[str] = Field(default_factory=list, max_length=32)
    viewer_id: str | None = Field(default=None, max_length=128)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(data: dict[str, Any] | list[Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _compute_request_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


def _signing_secret() -> bytes:
    return get_validated_signing_secret(
        "RJ_GAMMA_ANALYTICS_SIGNING_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )


def _compute_audit_checksum(
    *,
    dashboard_id: str,
    tenant_id: str,
    status: str,
    version: int,
    dashboard_name: str,
    embed_token_hmac: str,
    payload_json: str,
) -> str:
    material = _canonical_json(
        {
            "id": dashboard_id,
            "tenant_id": tenant_id,
            "status": status,
            "version": version,
            "dashboard_name": dashboard_name,
            "embed_token_hmac": embed_token_hmac,
            "payload_json": payload_json,
        }
    )
    return hmac.new(_signing_secret(), material.encode(), hashlib.sha256).hexdigest()


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(f"{encoded}{padding}".encode("ascii"))


def kahn_topological_sort(widgets: list[dict[str, Any]]) -> tuple[list[str], list[list[str]]]:
    """Validate dashboard widget DAG via Kahn's topological sort algorithm.

    Returns `(topological_order, execution_waves)` where each wave can render in parallel.
    Raises `F23DomainError(400, "R30_DAG_CYCLE_DETECTED", ...)` if any cycle exists.
    """
    keys: list[str] = []
    seen_keys: set[str] = set()
    for widget in widgets:
        key = str(widget["widget_key"]).strip()
        if key in seen_keys:
            raise F23DomainError(
                400,
                "R30_DUPLICATE_WIDGET_KEY",
                f"Duplicate widget_key detected: '{key}'.",
                {"widget_key": key},
            )
        seen_keys.add(key)
        keys.append(key)

    adjacency: dict[str, list[str]] = {k: [] for k in keys}
    in_degree: dict[str, int] = dict.fromkeys(keys, 0)

    for widget in widgets:
        node = str(widget["widget_key"]).strip()
        deps_raw = widget.get("depends_on", [])
        unique_deps: list[str] = []
        seen_dep: set[str] = set()
        for dep in deps_raw:
            dep_key = str(dep).strip()
            if dep_key == node:
                raise F23DomainError(
                    400,
                    "R30_DAG_CYCLE_DETECTED",
                    f"Widget dependency cycle detected: '{node}' depends on itself.",
                    {"cycle_nodes": [node]},
                )
            if dep_key not in seen_keys:
                raise F23DomainError(
                    400,
                    "R30_UNKNOWN_WIDGET_DEPENDENCY",
                    f"Widget '{node}' depends on unknown widget '{dep_key}'.",
                    {"widget_key": node, "missing_dependency": dep_key},
                )
            if dep_key not in seen_dep:
                seen_dep.add(dep_key)
                unique_deps.append(dep_key)
        for dep_key in unique_deps:
            adjacency[dep_key].append(node)
            in_degree[node] += 1

    queue: deque[str] = deque(sorted(k for k in keys if in_degree[k] == 0))
    topo_order: list[str] = []
    waves: list[list[str]] = []

    while queue:
        wave = list(queue)
        queue.clear()
        waves.append(wave)
        next_ready: list[str] = []
        for node in wave:
            topo_order.append(node)
            for neighbor in sorted(adjacency[node]):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    next_ready.append(neighbor)
        queue.extend(sorted(next_ready))

    if len(topo_order) != len(keys):
        cycle_nodes = sorted(k for k in keys if in_degree[k] > 0)
        raise F23DomainError(
            400,
            "R30_DAG_CYCLE_DETECTED",
            "Dashboard widget dependency graph contains a cycle.",
            {"cycle_nodes": cycle_nodes},
        )

    return topo_order, waves


def mint_scoped_embed_token(
    *,
    dashboard_id: str,
    tenant_id: str,
    scopes: list[str],
    ttl_seconds: int,
    allowed_origins: list[str],
    viewer_id: str | None = None,
    now_timestamp: int | None = None,
    signing_secret: bytes | None = None,
) -> dict[str, Any]:
    """Mint an HMAC-SHA256 signed scoped embed token."""
    issued_at = int(time.time()) if now_timestamp is None else now_timestamp
    expires_at = issued_at + ttl_seconds
    normalized_scopes = sorted({s.strip() for s in scopes if s.strip()})
    normalized_origins = sorted({o.strip() for o in allowed_origins if o.strip()})
    claims = {
        "dashboard_id": dashboard_id,
        "tenant_id": tenant_id,
        "scopes": normalized_scopes,
        "allowed_origins": normalized_origins,
        "viewer_id": viewer_id,
        "iat": issued_at,
        "exp": expires_at,
        "jti": f"emb_{uuid.uuid4().hex[:16]}",
    }
    encoded_claims = _b64url_encode(_canonical_json(claims).encode())
    secret = signing_secret or _signing_secret()
    signature = hmac.new(secret, encoded_claims.encode(), hashlib.sha256).hexdigest()
    token = f"{encoded_claims}.{signature}"
    return {
        "token": token,
        "token_hmac": signature,
        "dashboard_id": dashboard_id,
        "tenant_id": tenant_id,
        "scopes": normalized_scopes,
        "allowed_origins": normalized_origins,
        "issued_at": datetime.fromtimestamp(issued_at, tz=UTC).isoformat(),
        "expires_at": datetime.fromtimestamp(expires_at, tz=UTC).isoformat(),
        "ttl_seconds": ttl_seconds,
        "jti": claims["jti"],
    }


def verify_scoped_embed_token(
    token: str,
    *,
    expected_dashboard_id: str | None = None,
    expected_tenant_id: str | None = None,
    required_scope: str | None = None,
    now_timestamp: int | None = None,
    signing_secret: bytes | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify an HMAC-SHA256 signed scoped embed token using `hmac.compare_digest`."""
    if not token or "." not in token:
        return False, "Malformed embed token.", None
    encoded_claims, provided_sig = token.rsplit(".", 1)
    if not encoded_claims or not provided_sig:
        return False, "Malformed embed token segments.", None

    secret = signing_secret or _signing_secret()
    expected_sig = hmac.new(secret, encoded_claims.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, provided_sig):
        return False, "Invalid embed token signature.", None

    try:
        claims = json.loads(_b64url_decode(encoded_claims).decode())
    except (ValueError, UnicodeDecodeError):
        return False, "Invalid embed token claims encoding.", None

    current_ts = int(time.time()) if now_timestamp is None else now_timestamp
    if int(claims.get("exp", 0)) < current_ts:
        return False, "Embed token expired.", None
    if expected_dashboard_id is not None and claims.get("dashboard_id") != expected_dashboard_id:
        return False, "Embed token dashboard scope mismatch.", None
    if expected_tenant_id is not None and claims.get("tenant_id") != expected_tenant_id:
        return False, "Embed token tenant scope mismatch.", None
    if required_scope is not None and required_scope not in claims.get("scopes", []):
        return False, f"Missing required embed scope '{required_scope}'.", None

    return True, "ok", claims


def _aggregate_tenant_kpis(
    widgets: list[RjGammaDashboardWidgetF23],
    topo_order: list[str],
) -> dict[str, Any]:
    by_metric: dict[str, dict[str, Any]] = {}
    total_metric_value = 0.0
    series: list[dict[str, Any]] = []
    widget_by_key = {w.widget_key: w for w in widgets}

    for key in topo_order:
        w = widget_by_key[key]
        cfg = json.loads(w.config_json)
        raw_val = cfg.get("value", 0.0)
        try:
            numeric_val = float(raw_val)
        except (TypeError, ValueError):
            numeric_val = 0.0
        total_metric_value += numeric_val
        bucket = by_metric.setdefault(w.metric_type, {"count": 0, "sum_value": 0.0})
        bucket["count"] += 1
        bucket["sum_value"] = round(bucket["sum_value"] + numeric_val, 4)
        series.append(
            {
                "widget_key": w.widget_key,
                "metric_type": w.metric_type,
                "value": round(numeric_val, 4),
            }
        )

    return {
        "widget_count": len(widgets),
        "metric_type_counts": {k: v["count"] for k, v in sorted(by_metric.items())},
        "by_metric_type": dict(sorted(by_metric.items())),
        "total_metric_value": round(total_metric_value, 4),
        "series": series,
    }


def _serialize_widget(row: RjGammaDashboardWidgetF23) -> dict[str, Any]:
    return {
        "id": row.id,
        "dashboard_id": row.dashboard_id,
        "tenant_id": row.tenant_id,
        "widget_key": row.widget_key,
        "metric_type": row.metric_type,
        "depends_on": json.loads(row.depends_on_json),
        "config": json.loads(row.config_json),
        "created_at": row.created_at,
    }


def _serialize_dashboard(
    row: RjGammaExecDashboardF23,
    widgets: list[RjGammaDashboardWidgetF23],
    *,
    render_plan_ms: float,
) -> dict[str, Any]:
    expected_checksum = _compute_audit_checksum(
        dashboard_id=row.id,
        tenant_id=row.tenant_id,
        status=row.status,
        version=row.version,
        dashboard_name=row.dashboard_name,
        embed_token_hmac=row.embed_token_hmac,
        payload_json=row.payload_json,
    )
    checksum_valid = hmac.compare_digest(expected_checksum, row.audit_checksum)
    payload_obj = json.loads(row.payload_json)
    widget_dicts = [
        {
            "widget_key": w.widget_key,
            "metric_type": w.metric_type,
            "depends_on": json.loads(w.depends_on_json),
            "config": json.loads(w.config_json),
        }
        for w in widgets
    ]
    topo_order, waves = kahn_topological_sort(widget_dicts)
    kpi_summary = _aggregate_tenant_kpis(widgets, topo_order)
    elapsed_ms = round(render_plan_ms, 3)

    data = {
        "schema_version": SCHEMA_VERSION,
        "dashboard_id": row.id,
        "tenant_id": row.tenant_id,
        "status": row.status,
        "version": row.version,
        "dashboard_name": row.dashboard_name,
        "description": str(payload_obj.get("description", "")),
        "refresh_interval_seconds": payload_obj.get("refresh_interval_seconds", 60),
        "metadata": payload_obj.get("metadata", {}),
        "has_embed_token": bool(row.embed_token_hmac),
        "embed_token_hmac": row.embed_token_hmac,
        "widgets": [_serialize_widget(w) for w in widgets],
        "render_plan": {
            "algorithm": "kahns_topological_sort",
            "topological_order": topo_order,
            "execution_waves": waves,
            "wave_count": len(waves),
            "dag_valid": True,
        },
        "kpi_aggregation": kpi_summary,
        "render_plan_ms": elapsed_ms,
        "render_plan_sla_ms": RENDER_PLAN_SLA_MS,
        "render_plan_sla_ok": elapsed_ms < RENDER_PLAN_SLA_MS,
        "audit_checksum": row.audit_checksum,
        "checksum_valid": checksum_valid,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    cloudevent = build_cloudevent(
        event_type=EVENT_TYPE,
        source=EVENT_SOURCE,
        subject=row.id,
        tenant_id=row.tenant_id,
        data=data,
    )
    return {**data, "cloudevent": cloudevent}


class ExecDashboardsService:
    """Production service for R30-F23 embedded analytics and executive dashboards."""

    async def _load_widgets(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        dashboard_id: str,
    ) -> list[RjGammaDashboardWidgetF23]:
        return list(
            (
                await session.execute(
                    select(RjGammaDashboardWidgetF23)
                    .where(
                        RjGammaDashboardWidgetF23.dashboard_id == dashboard_id,
                        RjGammaDashboardWidgetF23.tenant_id == tenant_id,
                    )
                    .order_by(RjGammaDashboardWidgetF23.widget_key.asc())
                )
            )
            .scalars()
            .all()
        )

    async def _get_active_dashboard(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        dashboard_id: str,
    ) -> RjGammaExecDashboardF23:
        row = (
            await session.execute(
                select(RjGammaExecDashboardF23).where(
                    RjGammaExecDashboardF23.id == dashboard_id,
                    RjGammaExecDashboardF23.tenant_id == tenant_id,
                    RjGammaExecDashboardF23.status != "DELETED",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F23DomainError(
                404,
                "R30_DASHBOARD_NOT_FOUND",
                "Executive dashboard not found for this tenant.",
            )
        return row

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: DashboardCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        if F23_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F23DomainError(
                503,
                "R30_CIRCUIT_OPEN",
                "Executive dashboards circuit breaker is temporarily open for this tenant.",
            )

        widget_dicts = [w.model_dump() for w in req.widgets]
        kahn_topological_sort(widget_dicts)

        req_payload = {
            "dashboard_name": req.dashboard_name,
            "description": req.description,
            "refresh_interval_seconds": req.refresh_interval_seconds,
            "metadata": req.metadata,
            "widgets": widget_dicts,
        }
        req_hash = _compute_request_hash(req_payload)

        existing = (
            await session.execute(
                select(RjGammaExecDashboardF23).where(
                    RjGammaExecDashboardF23.tenant_id == tenant_id,
                    RjGammaExecDashboardF23.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.request_hash != req_hash:
                raise F23DomainError(
                    409,
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key was already used with a different request payload.",
                )
            widgets = await self._load_widgets(
                session=session,
                tenant_id=tenant_id,
                dashboard_id=existing.id,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return _serialize_dashboard(existing, widgets, render_plan_ms=elapsed_ms), False

        now_iso = _utc_now_iso()
        dashboard_id = f"dsh_{uuid.uuid4().hex[:20]}"
        payload_json = _canonical_json(req_payload)
        checksum = _compute_audit_checksum(
            dashboard_id=dashboard_id,
            tenant_id=tenant_id,
            status="ACTIVE",
            version=1,
            dashboard_name=req.dashboard_name,
            embed_token_hmac="",
            payload_json=payload_json,
        )
        row = RjGammaExecDashboardF23(
            id=dashboard_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status="ACTIVE",
            version=1,
            dashboard_name=req.dashboard_name,
            embed_token_hmac="",
            payload_json=payload_json,
            audit_checksum=checksum,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)

        widget_rows: list[RjGammaDashboardWidgetF23] = []
        for spec in req.widgets:
            w_row = RjGammaDashboardWidgetF23(
                id=f"wdg_{uuid.uuid4().hex[:20]}",
                dashboard_id=dashboard_id,
                tenant_id=tenant_id,
                widget_key=spec.widget_key.strip(),
                metric_type=spec.metric_type,
                depends_on_json=_canonical_json([d.strip() for d in spec.depends_on]),
                config_json=_canonical_json(spec.config),
                created_at=now_iso,
            )
            session.add(w_row)
            widget_rows.append(w_row)

        await session.commit()
        await session.refresh(row)
        F23_CIRCUIT_BREAKER.record_success(tenant_id)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_dashboard(row, widget_rows, render_plan_ms=elapsed_ms), True

    async def list_dashboards(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        started = time.perf_counter()
        rows = (
            (
                await session.execute(
                    select(RjGammaExecDashboardF23)
                    .where(
                        RjGammaExecDashboardF23.tenant_id == tenant_id,
                        RjGammaExecDashboardF23.status != "DELETED",
                    )
                    .order_by(RjGammaExecDashboardF23.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        results: list[dict[str, Any]] = []
        for row in rows:
            widgets = await self._load_widgets(
                session=session,
                tenant_id=tenant_id,
                dashboard_id=row.id,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            results.append(_serialize_dashboard(row, widgets, render_plan_ms=elapsed_ms))
        return results

    async def get_dashboard(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        dashboard_id: str,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_active_dashboard(
            session=session,
            tenant_id=tenant_id,
            dashboard_id=dashboard_id,
        )
        widgets = await self._load_widgets(
            session=session,
            tenant_id=tenant_id,
            dashboard_id=dashboard_id,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_dashboard(row, widgets, render_plan_ms=elapsed_ms)

    async def patch_dashboard(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        dashboard_id: str,
        req: DashboardPatchRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_active_dashboard(
            session=session,
            tenant_id=tenant_id,
            dashboard_id=dashboard_id,
        )
        if row.version != req.expected_version:
            raise F23DomainError(
                409,
                "R30_OPTIMISTIC_LOCK_CONFLICT",
                "Dashboard version mismatch; reload and retry.",
                {"expected_version": req.expected_version, "current_version": row.version},
            )

        payload_obj = json.loads(row.payload_json)
        if req.dashboard_name is not None:
            row.dashboard_name = req.dashboard_name
            payload_obj["dashboard_name"] = req.dashboard_name
        if req.status is not None:
            row.status = req.status
        if req.description is not None:
            payload_obj["description"] = req.description
        if req.refresh_interval_seconds is not None:
            payload_obj["refresh_interval_seconds"] = req.refresh_interval_seconds
        if req.metadata is not None:
            payload_obj["metadata"] = req.metadata

        if req.widgets is not None:
            widget_dicts = [w.model_dump() for w in req.widgets]
            kahn_topological_sort(widget_dicts)
            payload_obj["widgets"] = widget_dicts
            await session.execute(
                delete(RjGammaDashboardWidgetF23).where(
                    RjGammaDashboardWidgetF23.dashboard_id == dashboard_id,
                    RjGammaDashboardWidgetF23.tenant_id == tenant_id,
                )
            )
            now_iso = _utc_now_iso()
            for spec in req.widgets:
                session.add(
                    RjGammaDashboardWidgetF23(
                        id=f"wdg_{uuid.uuid4().hex[:20]}",
                        dashboard_id=dashboard_id,
                        tenant_id=tenant_id,
                        widget_key=spec.widget_key.strip(),
                        metric_type=spec.metric_type,
                        depends_on_json=_canonical_json([d.strip() for d in spec.depends_on]),
                        config_json=_canonical_json(spec.config),
                        created_at=now_iso,
                    )
                )

        row.version += 1
        row.payload_json = _canonical_json(payload_obj)
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            dashboard_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            dashboard_name=row.dashboard_name,
            embed_token_hmac=row.embed_token_hmac,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

        widgets = await self._load_widgets(
            session=session,
            tenant_id=tenant_id,
            dashboard_id=dashboard_id,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_dashboard(row, widgets, render_plan_ms=elapsed_ms)

    async def mint_embed_token(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        dashboard_id: str,
        req: EmbedTokenMintRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_active_dashboard(
            session=session,
            tenant_id=tenant_id,
            dashboard_id=dashboard_id,
        )
        minted = mint_scoped_embed_token(
            dashboard_id=row.id,
            tenant_id=row.tenant_id,
            scopes=req.scopes,
            ttl_seconds=req.ttl_seconds,
            allowed_origins=req.allowed_origins,
            viewer_id=req.viewer_id,
        )
        row.embed_token_hmac = minted["token_hmac"]
        row.version += 1
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            dashboard_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            dashboard_name=row.dashboard_name,
            embed_token_hmac=row.embed_token_hmac,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "schema_version": SCHEMA_VERSION,
            **minted,
            "dashboard_version": row.version,
            "audit_checksum": row.audit_checksum,
            "render_plan_ms": elapsed_ms,
            "render_plan_sla_ok": elapsed_ms < RENDER_PLAN_SLA_MS,
        }

    async def delete_dashboard(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        dashboard_id: str,
    ) -> dict[str, Any]:
        row = await self._get_active_dashboard(
            session=session,
            tenant_id=tenant_id,
            dashboard_id=dashboard_id,
        )
        row.status = "DELETED"
        row.version += 1
        row.updated_at = _utc_now_iso()
        row.audit_checksum = _compute_audit_checksum(
            dashboard_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            dashboard_name=row.dashboard_name,
            embed_token_hmac=row.embed_token_hmac,
            payload_json=row.payload_json,
        )
        session.add(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "dashboard_id": dashboard_id,
            "status": "DELETED",
            "version": row.version,
        }
