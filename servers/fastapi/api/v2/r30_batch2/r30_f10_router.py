"""Layer 3 fail-closed FastAPI v2 router for R30-F10 (R38 Unified AI Router & DLP Guardrails)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch2.r30_f10_ai_router import (
    EVENT_TYPE,
    F10_RATE_LIMITER,
    SCHEMA_VERSION,
    AiRouterPatchRequest,
    AiRouterRequest,
    F10DomainError,
    UnifiedAiRouterDlpService,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from models.sql.r30_f10_ai_router import RjGammaAiRoutingTraceF10
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F10_ROUTER = APIRouter(
    prefix="/rj_gamma/r38-unified-ai-router-dlp-guardrails",
    tags=["R30-F10 Unified AI Router & DLP Guardrails"],
)
_F10_SERVICE = UnifiedAiRouterDlpService()


def _err(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if extra_headers:
        headers.update(extra_headers)
    return JSONResponse(
        status_code=status_code,
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
        headers=headers,
    )


@API_V2_R30_F10_ROUTER.post("")
async def route_ai_request(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_pool_degradation: str | None = Header(default=None, alias="X-Simulate-Pool-Degradation"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F10_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Unified AI Router.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = AiRouterRequest.model_validate(await request.json())
        force_degraded = (x_simulate_pool_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F10_SERVICE.route_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
            force_degraded=force_degraded,
        )
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid AI router payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F10DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F10_ROUTER.get("")
async def list_ai_router_traces(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    rows = (
        await session.execute(
            select(RjGammaAiRoutingTraceF10)
            .where(
                RjGammaAiRoutingTraceF10.tenant_id == principal.tenant_id,
                RjGammaAiRoutingTraceF10.is_deleted.is_(False),
            )
            .order_by(RjGammaAiRoutingTraceF10.created_at.desc())
        )
    ).scalars().all()
    items = [_F10_SERVICE._serialize(row) for row in rows]
    response.headers["Cache-Control"] = "no-store"
    return {"items": items, "total": len(items)}


@API_V2_R30_F10_ROUTER.get("/usage")
async def get_ai_router_usage(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    result = await _F10_SERVICE.get_tenant_usage(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F10_ROUTER.get("/{trace_id}")
async def get_ai_router_trace(
    trace_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F10_SERVICE.get_trace(session=session, tenant_id=principal.tenant_id, trace_id=trace_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F10DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F10_ROUTER.patch("/{trace_id}")
async def patch_ai_router_trace(
    trace_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = AiRouterPatchRequest.model_validate(await request.json())
        result = await _F10_SERVICE.patch_trace(session=session, tenant_id=principal.tenant_id, trace_id=trace_id, req=req)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid AI router patch payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F10DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F10_ROUTER.get("/{trace_id}/stream", response_model=None)
async def stream_ai_router_trace(trace_id: str, request: Request, session: AsyncSession = _SESSION_DEP) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        trace = await _F10_SERVICE.get_trace(session=session, tenant_id=principal.tenant_id, trace_id=trace_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F10DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = trace["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {trace['resource_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@API_V2_R30_F10_ROUTER.delete("/{trace_id}")
async def delete_ai_router_trace(
    trace_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F10_SERVICE.delete_trace_preserving_usage(session=session, tenant_id=principal.tenant_id, trace_id=trace_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F10DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
