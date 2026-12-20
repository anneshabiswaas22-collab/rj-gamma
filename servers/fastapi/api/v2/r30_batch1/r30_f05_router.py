"""FastAPI v2 router for R30-F05 (R11 Multiplayer Live Deck Co-Editing)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator

from core.r30_batch1.r30_f05_multiplayer import (
    EVENT_TYPE_V1,
    F05DomainError,
    SessionCreateRequest,
    SessionEditRequest,
    create_session,
    delete_session_cascade,
    edit_session,
    get_session,
    list_sessions,
    verify_session_audit_chain,
)
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F05_ROUTER = APIRouter(
    prefix="/rj_gamma/r11-multiplayer-live-deck-co-editing",
    tags=["R30-F05 Multiplayer Co-Editing"],
)


def _domain_error_response(exc: F05DomainError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.to_dict(),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F05_ROUTER.post("")
async def create_multiplayer_session_endpoint(
    payload: SessionCreateRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    tenant_id: str | None = Query(default=None),
    db: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            db,
            required_role="editor",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        session_response, status_code = await create_session(
            db,
            tenant_id=principal.tenant_id,
            idempotency_key=idempotency_key or "",
            request=payload,
        )
    except F05DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=status_code,
        content=session_response.model_dump(),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F05_ROUTER.get("")
async def list_multiplayer_sessions_endpoint(
    request: Request,
    tenant_id: str | None = Query(default=None),
    db: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            db,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        listing = await list_sessions(db, tenant_id=principal.tenant_id)
    except F05DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=200,
        content=listing,
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F05_ROUTER.get("/{session_id}")
async def get_multiplayer_session_endpoint(
    session_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    db: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            db,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        session_response = await get_session(
            db,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except F05DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=200,
        content=session_response.model_dump(),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F05_ROUTER.patch("/{session_id}/edit")
async def edit_multiplayer_session_endpoint(
    session_id: str,
    payload: SessionEditRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
    db: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            db,
            required_role="editor",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        updated = await edit_session(
            db,
            tenant_id=principal.tenant_id,
            session_id=session_id,
            request=payload,
        )
    except F05DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=200,
        content=updated.model_dump(),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F05_ROUTER.get("/{session_id}/verify")
async def verify_multiplayer_session_endpoint(
    session_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    db: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            db,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        verification = await verify_session_audit_chain(
            db,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except F05DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=200,
        content=verification.model_dump(),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F05_ROUTER.get("/{session_id}/stream")
async def stream_multiplayer_session_endpoint(
    session_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    db: AsyncSession = _SESSION_DEP,
):
    try:
        principal = await authenticate_request_async(
            request,
            db,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        snapshot = await get_session(
            db,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except F05DomainError as exc:
        return _domain_error_response(exc)

    envelope = {
        "specversion": "1.0",
        "type": EVENT_TYPE_V1,
        "source": f"/rj_gamma/r11-multiplayer-live-deck-co-editing/{session_id}",
        "id": f"{session_id}:v{snapshot.version}",
        "data": snapshot.model_dump(),
    }

    async def _event_generator() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE_V1}\n"
        yield f"data: {json.dumps(envelope, sort_keys=True, separators=(',', ':'))}\n\n"

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@API_V2_R30_F05_ROUTER.delete("/{session_id}")
async def delete_multiplayer_session_endpoint(
    session_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    db: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            db,
            required_role="admin",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        deletion = await delete_session_cascade(
            db,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except F05DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=200,
        content=deletion,
        headers={"Cache-Control": "no-store"},
    )
