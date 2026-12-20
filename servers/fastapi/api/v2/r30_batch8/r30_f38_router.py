"""Layer 3 fail-closed FastAPI v2 router for R30-F38 (Standalone Web Application)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch8.r30_f38_standalone_web import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    CompleteOnboardingStepRequest,
    F38DomainError,
    StandaloneWebApplicationService,
    WebShellCreateRequest,
    WebShellPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F38_SERVICE = StandaloneWebApplicationService()

API_V2_R30_F38_ROUTER = APIRouter(
    prefix="/rj_gamma/standalone-web-application",
    tags=["R30-F38 Standalone Web"],
)


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
    )


@API_V2_R30_F38_ROUTER.post("")
async def create_web_shell(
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
        req = WebShellCreateRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid standalone web shell payload.", {"error": str(exc)})
    try:
        data, created = await _F38_SERVICE.create_shell(
            session, tenant_id=principal.tenant_id, idempotency_key=idempotency_key.strip(), req=req
        )
    except F38DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=201 if created else 200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F38_ROUTER.get("")
async def list_web_shells(request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F38_SERVICE.list_shells(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


@API_V2_R30_F38_ROUTER.get("/{shell_id}")
async def get_web_shell(
    shell_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F38_SERVICE.get_shell(session, tenant_id=principal.tenant_id, shell_id=shell_id)
    except F38DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F38_ROUTER.patch("/{shell_id}")
async def patch_web_shell(
    shell_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        req = WebShellPatchRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid web shell patch payload.", {"error": str(exc)})
    try:
        data = await _F38_SERVICE.patch_shell(
            session, tenant_id=principal.tenant_id, shell_id=shell_id, req=req
        )
    except F38DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F38_ROUTER.post("/{shell_id}/complete-step")
async def complete_onboarding_step(
    shell_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        req = CompleteOnboardingStepRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid onboarding step payload.", {"error": str(exc)})
    try:
        data = await _F38_SERVICE.complete_step(
            session, tenant_id=principal.tenant_id, shell_id=shell_id, req=req
        )
    except F38DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F38_ROUTER.get("/{shell_id}/command-palette")
async def get_command_palette(
    shell_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F38_SERVICE.get_command_palette(
            session, tenant_id=principal.tenant_id, shell_id=shell_id, roles=principal.roles
        )
    except F38DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F38_ROUTER.get("/{shell_id}/stream")
async def stream_web_shell(
    shell_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F38_SERVICE.get_shell(session, tenant_id=principal.tenant_id, shell_id=shell_id)
    except F38DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(data['cloudevent'])}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@API_V2_R30_F38_ROUTER.delete("/{shell_id}")
async def delete_web_shell(
    shell_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F38_SERVICE.delete_shell(session, tenant_id=principal.tenant_id, shell_id=shell_id)
    except F38DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)
