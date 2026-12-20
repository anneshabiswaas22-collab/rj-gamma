"""Layer 3 fail-closed FastAPI v2 router for R30-F34 (Offline-First Responsive PWA & Push Alerts)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch7.r30_f34_pwa_sync import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    F34DomainError,
    OfflinePwaSyncService,
    PwaReplayQueueRequest,
    PwaSyncCreateRequest,
    PwaSyncPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F34_SERVICE = OfflinePwaSyncService()

API_V2_R30_F34_ROUTER = APIRouter(
    prefix="/rj_gamma/offline-first-responsive-pwa-push-alerts",
    tags=["R30-F34 Offline PWA"],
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


@API_V2_R30_F34_ROUTER.post("")
async def create_sync_cursor(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    if not idempotency_key or not idempotency_key.strip():
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")
    try:
        raw = await request.json()
        req = PwaSyncCreateRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid PWA sync cursor payload.", {"error": str(exc)})
    try:
        data, created = await _F34_SERVICE.create_cursor(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idempotency_key.strip(),
            req=req,
        )
    except F34DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(
        status_code=201 if created else 200,
        headers={"Cache-Control": "no-store"},
        content=data,
    )


@API_V2_R30_F34_ROUTER.get("")
async def list_sync_cursors(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="viewer",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F34_SERVICE.list_cursors(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


@API_V2_R30_F34_ROUTER.get("/{cursor_id}")
async def get_sync_cursor(
    cursor_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="viewer",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F34_SERVICE.get_cursor(
            session,
            tenant_id=principal.tenant_id,
            cursor_id=cursor_id,
        )
    except F34DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F34_ROUTER.patch("/{cursor_id}")
async def patch_sync_cursor(
    cursor_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        raw = await request.json()
        req = PwaSyncPatchRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid PWA sync patch payload.", {"error": str(exc)})
    try:
        data = await _F34_SERVICE.patch_cursor(
            session,
            tenant_id=principal.tenant_id,
            cursor_id=cursor_id,
            req=req,
        )
    except F34DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F34_ROUTER.post("/{cursor_id}/replay-queue")
async def replay_offline_queue(
    cursor_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        raw = await request.json()
        req = PwaReplayQueueRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid replay queue payload.", {"error": str(exc)})
    try:
        data = await _F34_SERVICE.replay_queue(
            session,
            tenant_id=principal.tenant_id,
            cursor_id=cursor_id,
            req=req,
        )
    except F34DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F34_ROUTER.get("/{cursor_id}/stream")
async def stream_sync_cursor(
    cursor_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="viewer",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F34_SERVICE.get_cursor(
            session,
            tenant_id=principal.tenant_id,
            cursor_id=cursor_id,
        )
    except F34DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(data['cloudevent'])}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@API_V2_R30_F34_ROUTER.delete("/{cursor_id}")
async def delete_sync_cursor(
    cursor_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F34_SERVICE.delete_cursor(
            session,
            tenant_id=principal.tenant_id,
            cursor_id=cursor_id,
        )
    except F34DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)
