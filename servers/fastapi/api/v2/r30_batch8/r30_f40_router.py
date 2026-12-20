"""Layer 3 fail-closed FastAPI v2 router for R30-F40 (Final Platform Integration)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch8.r30_f40_platform_integration import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    F40DomainError,
    PlatformHandoffRequest,
    PlatformIntegrationCreateRequest,
    PlatformIntegrationPatchRequest,
    PlatformIntegrationService,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F40_SERVICE = PlatformIntegrationService()

API_V2_R30_F40_ROUTER = APIRouter(
    prefix="/rj_gamma/final-platform-integration",
    tags=["R30-F40 Final Platform Integration"],
)


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
    )


@API_V2_R30_F40_ROUTER.post("")
async def create_integration(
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
        req = PlatformIntegrationCreateRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid platform integration payload.", {"error": str(exc)})
    try:
        data, created = await _F40_SERVICE.create_integration(
            session, tenant_id=principal.tenant_id, idempotency_key=idempotency_key.strip(), req=req
        )
    except F40DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=201 if created else 200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F40_ROUTER.get("")
async def list_integrations(request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F40_SERVICE.list_integrations(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


@API_V2_R30_F40_ROUTER.get("/{integration_id}")
async def get_integration(
    integration_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F40_SERVICE.get_integration(session, tenant_id=principal.tenant_id, integration_id=integration_id)
    except F40DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F40_ROUTER.patch("/{integration_id}")
async def patch_integration(
    integration_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        req = PlatformIntegrationPatchRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid platform integration patch.", {"error": str(exc)})
    try:
        data = await _F40_SERVICE.patch_integration(
            session, tenant_id=principal.tenant_id, integration_id=integration_id, req=req
        )
    except F40DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F40_ROUTER.post("/{integration_id}/handoff")
async def emit_platform_handoff(
    integration_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        req = PlatformHandoffRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid handoff payload.", {"error": str(exc)})
    try:
        data = await _F40_SERVICE.emit_handoff(
            session, tenant_id=principal.tenant_id, integration_id=integration_id, req=req
        )
    except F40DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F40_ROUTER.get("/{integration_id}/stream")
async def stream_integration(integration_id: str, request: Request, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F40_SERVICE.get_integration(session, tenant_id=principal.tenant_id, integration_id=integration_id)
    except F40DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(data['cloudevent'])}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@API_V2_R30_F40_ROUTER.delete("/{integration_id}")
async def delete_integration(
    integration_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F40_SERVICE.delete_integration(
            session, tenant_id=principal.tenant_id, integration_id=integration_id
        )
    except F40DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)
