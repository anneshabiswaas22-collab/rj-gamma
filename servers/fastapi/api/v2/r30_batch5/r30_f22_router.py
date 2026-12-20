"""Layer 3 fail-closed FastAPI v2 router for R30-F22 (R11 CRDT Multiplayer Co-Editing & Presence)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch5.r30_f22_crdt_presence import (
    EVENT_TYPE,
    F22_RATE_LIMITER,
    SCHEMA_VERSION,
    CrdtApplyOpRequest,
    CrdtPresenceService,
    CrdtSessionCreateRequest,
    CrdtSessionPatchRequest,
    F22DomainError,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F22_ROUTER = APIRouter(
    prefix="/rj_gamma/r11-crdt-multiplayer-co-editing-presence",
    tags=["R30-F22 R11 CRDT Multiplayer Co-Editing & Presence"],
)
_F22_SERVICE = CrdtPresenceService()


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
        content={
            "schema_version": SCHEMA_VERSION,
            "code": code,
            "message": message,
            "details": details or {},
        },
        headers=headers,
    )


@API_V2_R30_F22_ROUTER.post("")
async def create_session(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F22_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for CRDT Co-Editing & Presence.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = CrdtSessionCreateRequest.model_validate(await request.json())
        result, created = await _F22_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid CRDT session payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F22DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F22_ROUTER.get("")
async def list_sessions(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F22_SERVICE.list_sessions(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F22_ROUTER.get("/{session_id}")
async def get_session(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F22_SERVICE.get_session(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F22DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F22_ROUTER.patch("/{session_id}")
async def patch_session(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = CrdtSessionPatchRequest.model_validate(await request.json())
        result = await _F22_SERVICE.patch_session(
            session=session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            session_id=session_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid CRDT session patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F22DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F22_ROUTER.post("/{session_id}/apply-op")
async def apply_op(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F22_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for CRDT operations.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        req = CrdtApplyOpRequest.model_validate(await request.json())
        result = await _F22_SERVICE.apply_op(
            session=session,
            tenant_id=principal.tenant_id,
            default_actor_id=principal.actor_id,
            session_id=session_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid CRDT operation payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F22DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F22_ROUTER.get("/{session_id}/stream", response_model=None)
async def stream_session(
    session_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        state = await _F22_SERVICE.get_session(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F22DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = state["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {state['session_id']}-{state['lamport_clock']}\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F22_ROUTER.delete("/{session_id}")
async def delete_session(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F22_SERVICE.delete_session(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F22DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
