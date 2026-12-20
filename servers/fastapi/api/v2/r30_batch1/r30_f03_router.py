"""FastAPI v2 router for Feature R30-F03 (Live R37 SQL Chart & KPI Data Binding)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator

from core.r30_batch1.r30_f03_live_binding import (
    DeltaPatchRequest,
    LiveBindingCreateRequest,
    LiveBindingError,
    apply_delta,
    compact_binding,
    create_binding,
    delete_binding,
    get_binding,
    list_bindings,
)
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

SSE_EVENT_TYPE = "com.atelier.r30.live_r37_sql_chart_kpi_data_binding.v1"

API_V2_R30_F03_ROUTER = APIRouter(
    prefix="/rj_gamma/live-r37-sql-chart-kpi-data-binding",
    tags=["R30-F03 Live SQL Binding"],
)


def _correlation_id(request: Request, fallback: str | None = None) -> str:
    header_corr = (request.headers.get("x-correlation-id") or "").strip()
    return header_corr or (fallback or "corr_r30_f03")


def _domain_error_response(exc: LiveBindingError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.to_dict(),
        headers={"X-Correlation-Id": exc.correlation_id, "Cache-Control": "no-store"},
    )


@API_V2_R30_F03_ROUTER.post("")
async def create_live_binding_endpoint(
    request: Request,
    payload: LiveBindingCreateRequest,
    response: Response,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
):
    """Create a live SQL chart/KPI binding with mandatory Idempotency-Key."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="editor",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    corr_id = _correlation_id(request, payload.correlation_id)
    idempotency_key = (request.headers.get("idempotency-key") or "").strip()
    if not idempotency_key:
        return JSONResponse(
            status_code=400,
            content={
                "code": "R30_MISSING_IDEMPOTENCY_KEY",
                "message": "Idempotency-Key header is required.",
                "http_status": 400,
                "retryable": False,
                "correlation_id": corr_id,
            },
            headers={"X-Correlation-Id": corr_id, "Cache-Control": "no-store"},
        )

    try:
        result, created = await create_binding(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idempotency_key,
            req=payload,
            correlation_id=corr_id,
        )
    except LiveBindingError as exc:
        return _domain_error_response(exc)

    response.status_code = 201 if created else 200
    response.headers["Cache-Control"] = "no-store"
    return JSONResponse(
        status_code=201 if created else 200,
        content=result.model_dump(),
        headers={"X-Correlation-Id": corr_id, "Cache-Control": "no-store"},
    )


@API_V2_R30_F03_ROUTER.get("")
async def list_live_bindings_endpoint(
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
):
    """List tenant-scoped live SQL bindings."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    corr_id = _correlation_id(request)
    items, degraded, latency_ms = await list_bindings(
        session,
        tenant_id=principal.tenant_id,
        correlation_id=corr_id,
    )
    return JSONResponse(
        status_code=200,
        content={
            "items": [item.model_dump() for item in items],
            "count": len(items),
            "tenant_id": principal.tenant_id,
            "degraded_fallback_used": degraded,
            "latency_ms": latency_ms,
            "correlation_id": corr_id,
        },
        headers={"X-Correlation-Id": corr_id, "Cache-Control": "no-store"},
    )


@API_V2_R30_F03_ROUTER.get("/{binding_id}")
async def get_live_binding_endpoint(
    binding_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
):
    """Retrieve a single tenant-owned live SQL binding."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    corr_id = _correlation_id(request)
    try:
        result = await get_binding(
            session,
            tenant_id=principal.tenant_id,
            binding_id=binding_id,
            correlation_id=corr_id,
        )
    except LiveBindingError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=200,
        content=result.model_dump(),
        headers={"X-Correlation-Id": corr_id, "Cache-Control": "no-store"},
    )


@API_V2_R30_F03_ROUTER.patch("/{binding_id}/delta")
async def patch_live_binding_delta_endpoint(
    binding_id: str,
    request: Request,
    payload: DeltaPatchRequest,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
):
    """Apply an optimistically locked Lamport-ordered delta to a binding."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="editor",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    corr_id = _correlation_id(request)
    try:
        result = await apply_delta(
            session,
            tenant_id=principal.tenant_id,
            binding_id=binding_id,
            patch=payload,
            correlation_id=corr_id,
        )
    except LiveBindingError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=200,
        content=result.model_dump(),
        headers={"X-Correlation-Id": corr_id, "Cache-Control": "no-store"},
    )


@API_V2_R30_F03_ROUTER.post("/{binding_id}/compact")
async def compact_live_binding_endpoint(
    binding_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
):
    """Compact accumulated deltas into a deterministic snapshot."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="editor",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    corr_id = _correlation_id(request)
    try:
        result, compacted_deltas = await compact_binding(
            session,
            tenant_id=principal.tenant_id,
            binding_id=binding_id,
            correlation_id=corr_id,
        )
    except LiveBindingError as exc:
        return _domain_error_response(exc)

    body = result.model_dump()
    body["compacted_deltas"] = compacted_deltas
    return JSONResponse(
        status_code=200,
        content=body,
        headers={"X-Correlation-Id": corr_id, "Cache-Control": "no-store"},
    )


@API_V2_R30_F03_ROUTER.get("/{binding_id}/stream")
async def stream_live_binding_endpoint(
    binding_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
):
    """Stream live SQL binding snapshot over Server-Sent Events (SSE)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    corr_id = _correlation_id(request)
    try:
        snapshot = await get_binding(
            session,
            tenant_id=principal.tenant_id,
            binding_id=binding_id,
            correlation_id=corr_id,
        )
    except LiveBindingError as exc:
        return _domain_error_response(exc)

    event_payload = {
        "type": SSE_EVENT_TYPE,
        "binding_id": snapshot.id,
        "tenant_id": snapshot.tenant_id,
        "version": snapshot.version,
        "lamport_clock": snapshot.lamport_clock,
        "status": snapshot.status,
        "spec": snapshot.spec,
        "state": snapshot.state,
        "audit_checksum": snapshot.audit_checksum,
        "degraded_fallback_used": snapshot.degraded_fallback_used,
        "latency_ms": snapshot.latency_ms,
        "correlation_id": corr_id,
    }

    async def _event_stream() -> AsyncGenerator[str, None]:
        encoded = json.dumps(event_payload, sort_keys=True, separators=(",", ":"))
        yield f"event: {SSE_EVENT_TYPE}\ndata: {encoded}\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "X-Correlation-Id": corr_id,
        },
    )


@API_V2_R30_F03_ROUTER.delete("/{binding_id}")
async def delete_live_binding_endpoint(
    binding_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
):
    """Admin-only cascading delete of a live SQL binding and all delta snapshots."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="admin",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    corr_id = _correlation_id(request)
    try:
        result = await delete_binding(
            session,
            tenant_id=principal.tenant_id,
            binding_id=binding_id,
            correlation_id=corr_id,
        )
    except LiveBindingError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=200,
        content=result,
        headers={"X-Correlation-Id": corr_id, "Cache-Control": "no-store"},
    )
