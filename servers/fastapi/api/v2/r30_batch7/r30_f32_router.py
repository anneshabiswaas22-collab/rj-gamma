"""Layer 3 fail-closed FastAPI v2 router for R30-F32 (Sandboxed Plugin & Marketplace Hook Runtime)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch7.r30_f32_plugin_runtime import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    ExtensionInstallRequest,
    ExtensionPatchRequest,
    F32DomainError,
    HookInvokeRequest,
    PluginRuntimeService,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F32_SERVICE = PluginRuntimeService()

API_V2_R30_F32_ROUTER = APIRouter(
    prefix="/rj_gamma/sandboxed-plugin-marketplace-hook-runtime",
    tags=["R30-F32 Plugin Runtime"],
)


def _err(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={
            "schema_version": SCHEMA_VERSION,
            "code": code,
            "message": message,
            "details": details or {},
        },
    )


@API_V2_R30_F32_ROUTER.post("")
async def install_extension(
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
        raw = await request.json()
        req = ExtensionInstallRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid extension install payload.", {"error": str(exc)})
    try:
        data, created = await _F32_SERVICE.install_extension(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idempotency_key.strip(),
            req=req,
        )
    except F32DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(
        status_code=201 if created else 200,
        headers={"Cache-Control": "no-store"},
        content=data,
    )


@API_V2_R30_F32_ROUTER.get("")
async def list_extensions(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F32_SERVICE.list_extensions(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


@API_V2_R30_F32_ROUTER.get("/{extension_id}")
async def get_extension(
    extension_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F32_SERVICE.get_extension(
            session,
            tenant_id=principal.tenant_id,
            extension_id=extension_id,
        )
    except F32DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F32_ROUTER.patch("/{extension_id}")
async def patch_extension(
    extension_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        raw = await request.json()
        req = ExtensionPatchRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid extension patch payload.", {"error": str(exc)})
    try:
        data = await _F32_SERVICE.patch_extension(
            session,
            tenant_id=principal.tenant_id,
            extension_id=extension_id,
            req=req,
        )
    except F32DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F32_ROUTER.post("/{extension_id}/invoke")
async def invoke_extension_hook(
    extension_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        raw = await request.json()
        req = HookInvokeRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid hook invoke payload.", {"error": str(exc)})
    try:
        data = await _F32_SERVICE.invoke_hook(
            session,
            tenant_id=principal.tenant_id,
            extension_id=extension_id,
            req=req,
        )
    except F32DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F32_ROUTER.get("/{extension_id}/stream")
async def stream_extension_events(
    extension_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F32_SERVICE.get_extension(
            session,
            tenant_id=principal.tenant_id,
            extension_id=extension_id,
        )
    except F32DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(data['cloudevent'])}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@API_V2_R30_F32_ROUTER.delete("/{extension_id}")
async def delete_extension(
    extension_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F32_SERVICE.delete_extension(
            session,
            tenant_id=principal.tenant_id,
            extension_id=extension_id,
        )
    except F32DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)
