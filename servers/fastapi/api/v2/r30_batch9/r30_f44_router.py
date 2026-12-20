"""Layer 3 fail-closed FastAPI v2 router for R30-F44 (Multi-Player CRDT Slide Canvas & Pins)."""

from __future__ import annotations

from typing import Any

from core.r30_batch9.r30_f44_crdt_slide_canvas import (
    SCHEMA_VERSION,
    CrdtSlideCanvasService,
    CrdtSlideDocCreateRequest,
    CrdtSlideDocPatchRequest,
    F44DomainError,
    sse_event_stream,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F44_SERVICE = CrdtSlideCanvasService()

PRIMARY_PREFIX = "/api/v2/rj_gamma/multi-player-crdt-slide-canvas-pins"
ALIAS_PREFIX = "/api/v2/rj_gamma/f44/crdt-canvas"

router = APIRouter(tags=["R30-F44 CRDT Slide Canvas & Pins"])


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
    )


async def _create_doc(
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
        req = CrdtSlideDocCreateRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid CRDT slide doc payload.", {"error": str(exc)})
    try:
        data, created = await _F44_SERVICE.create_doc(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            idempotency_key=idempotency_key.strip(),
            req=req,
        )
    except F44DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=201 if created else 200, headers={"Cache-Control": "no-store"}, content=data)


async def _list_docs(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F44_SERVICE.list_docs(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


async def _stream_events(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F44_SERVICE.list_docs(session, tenant_id=principal.tenant_id)
    return StreamingResponse(
        sse_event_stream(principal.tenant_id, items),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _get_doc(
    item_id: str,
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
        data = await _F44_SERVICE.get_doc(session, tenant_id=principal.tenant_id, doc_id=item_id)
    except F44DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


async def _patch_doc(
    item_id: str,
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
        req = CrdtSlideDocPatchRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid CRDT slide doc patch.", {"error": str(exc)})
    try:
        data = await _F44_SERVICE.patch_doc(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            doc_id=item_id,
            req=req,
        )
    except F44DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


async def _delete_doc(
    item_id: str,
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
        data = await _F44_SERVICE.delete_doc(session, tenant_id=principal.tenant_id, doc_id=item_id)
    except F44DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


for _prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
    router.add_api_route(_prefix, _create_doc, methods=["POST"])
    router.add_api_route(_prefix, _list_docs, methods=["GET"])
    router.add_api_route(f"{_prefix}/events/stream", _stream_events, methods=["GET"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _get_doc, methods=["GET"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _patch_doc, methods=["PATCH"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _delete_doc, methods=["DELETE"])
