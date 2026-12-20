"""Layer 3 fail-closed FastAPI v2 router for R30-F42 (Live R37 SQL BI & R07 Auto-Refresh Charts)."""

from __future__ import annotations

from typing import Any

from core.r30_batch9.r30_f42_live_bi_charts import (
    SCHEMA_VERSION,
    F42DomainError,
    LiveBiChartsService,
    LiveChartCreateRequest,
    LiveChartPatchRequest,
    generate_sse_events,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F42_SERVICE = LiveBiChartsService()

router = APIRouter(tags=["R30-F42 Live SQL BI Charts"])

PRIMARY_PREFIX = "/api/v2/rj_gamma/live-r37-sql-bi-r07-auto-refresh-charts"
ALIAS_PREFIX = "/api/v2/rj_gamma/f42/live-charts"
_PREFIXES = (PRIMARY_PREFIX, ALIAS_PREFIX)


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
    )


async def _create_handler(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    if not idempotency_key or not idempotency_key.strip():
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")
    try:
        req = LiveChartCreateRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid live BI chart payload.", {"error": str(exc)})
    try:
        data, created = await _F42_SERVICE.create_binding(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            idempotency_key=idempotency_key.strip(),
            req=req,
        )
    except F42DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=201 if created else 200, headers={"Cache-Control": "no-store"}, content=data)


async def _list_handler(request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        items = await _F42_SERVICE.list_bindings(session, tenant_id=principal.tenant_id)
    except F42DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


async def _stream_handler(request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        items = await _F42_SERVICE.list_bindings(session, tenant_id=principal.tenant_id)
    except F42DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return StreamingResponse(
        generate_sse_events(principal.tenant_id, items),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _get_handler(
    item_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F42_SERVICE.get_binding(session, tenant_id=principal.tenant_id, item_id=item_id)
    except F42DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


async def _patch_handler(
    item_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        req = LiveChartPatchRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid live BI chart patch.", {"error": str(exc)})
    try:
        data = await _F42_SERVICE.patch_binding(session, tenant_id=principal.tenant_id, item_id=item_id, req=req)
    except F42DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


async def _delete_handler(
    item_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F42_SERVICE.delete_binding(session, tenant_id=principal.tenant_id, item_id=item_id)
    except F42DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


for _prefix in _PREFIXES:
    router.add_api_route(_prefix, _create_handler, methods=["POST"])
    router.add_api_route(_prefix, _list_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/events/stream", _stream_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _get_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _patch_handler, methods=["PATCH"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _delete_handler, methods=["DELETE"])
