"""Layer 3 fail-closed FastAPI v2 router for R30-F06 (R02 Narrated Async Video Pitch Export)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch2.r30_f06_video_pitch import (
    EVENT_TYPE,
    ROUTE_PREFIX,
    SCHEMA_VERSION,
    F06DomainError,
    NarratedVideoPitchService,
    VideoPitchExportCreateRequest,
    VideoPitchExportPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F06_ROUTER = APIRouter(
    prefix=ROUTE_PREFIX,
    tags=["R30-F06 Narrated Async Video Pitch Export"],
)
_F06_SERVICE = NarratedVideoPitchService()


def _err(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "schema_version": SCHEMA_VERSION,
            "code": code,
            "message": message,
            "details": details or {},
        },
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F06_ROUTER.post("")
async def create_narrated_video_pitch_export(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_pool_degradation: str | None = Header(
        default=None,
        alias="X-Simulate-Pool-Degradation",
    ),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        raw = await request.json()
    except (ValueError, json.JSONDecodeError):
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")

    try:
        req = VideoPitchExportCreateRequest.model_validate(raw)
        force_degraded = (x_simulate_pool_degradation or "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        result, created = await _F06_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
            force_degraded=force_degraded,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Request validation failed.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F06DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F06_ROUTER.get("")
async def list_narrated_video_pitch_exports(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F06_SERVICE.list_exports(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {
        "schema_version": SCHEMA_VERSION,
        "tenant_id": principal.tenant_id,
        "items": items,
        "count": len(items),
    }


@API_V2_R30_F06_ROUTER.get("/{export_id}")
async def get_narrated_video_pitch_export(
    export_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F06_SERVICE.get_export(
            session=session,
            tenant_id=principal.tenant_id,
            export_id=export_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F06DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F06_ROUTER.patch("/{export_id}")
async def patch_narrated_video_pitch_export(
    export_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        raw = await request.json()
    except (ValueError, json.JSONDecodeError):
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")

    try:
        req = VideoPitchExportPatchRequest.model_validate(raw)
        result = await _F06_SERVICE.patch_export(
            session=session,
            tenant_id=principal.tenant_id,
            export_id=export_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid export update payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F06DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F06_ROUTER.get("/{export_id}/stream", response_model=None)
async def stream_narrated_video_pitch_export(
    export_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        events = await _F06_SERVICE.build_stream_events(
            session=session,
            tenant_id=principal.tenant_id,
            export_id=export_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F06DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    async def _event_stream() -> AsyncGenerator[str, None]:
        for evt in events:
            yield (
                f"id: {evt['id']}\n"
                f"event: {EVENT_TYPE}\n"
                f"data: {json.dumps(evt, sort_keys=True, separators=(',', ':'))}\n\n"
            )

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@API_V2_R30_F06_ROUTER.delete("/{export_id}")
async def delete_narrated_video_pitch_export(
    export_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F06_SERVICE.delete_export_cascading(
            session=session,
            tenant_id=principal.tenant_id,
            export_id=export_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F06DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
