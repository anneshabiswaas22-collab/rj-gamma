"""Layer 3 fail-closed FastAPI v2 router for R30-F29 (R02 Multilingual TTS & R10 Voice Command Mode)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch6.r30_f29_voice_tts import (
    EVENT_TYPE,
    F29_RATE_LIMITER,
    SCHEMA_VERSION,
    F29DomainError,
    VoiceCommandRequest,
    VoiceTtsCreateRequest,
    VoiceTtsPatchRequest,
    VoiceTtsService,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F29_ROUTER = APIRouter(
    prefix="/rj_gamma/r02-multilingual-tts-r10-voice-command-mode",
    tags=["R30-F29 Voice & TTS"],
)
_F29_SERVICE = VoiceTtsService()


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


@API_V2_R30_F29_ROUTER.post("")
async def create_voice_tts_session(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F29_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Voice/TTS sessions.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = VoiceTtsCreateRequest.model_validate(await request.json())
        result, created = await _F29_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid Voice/TTS session payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F29DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F29_ROUTER.get("")
async def list_voice_tts_sessions(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F29_SERVICE.list_sessions(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F29_ROUTER.get("/{session_id}")
async def get_voice_tts_session(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F29_SERVICE.get_session(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F29DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F29_ROUTER.patch("/{session_id}")
async def patch_voice_tts_session(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = VoiceTtsPatchRequest.model_validate(await request.json())
        result = await _F29_SERVICE.patch_session(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid Voice/TTS session patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F29DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F29_ROUTER.post("/{session_id}/voice-command")
async def run_voice_command(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F29_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for voice commands.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        req = VoiceCommandRequest.model_validate(await request.json())
        result = await _F29_SERVICE.execute_voice_command(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid voice command payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F29DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F29_ROUTER.get("/{session_id}/audio", response_model=None)
async def download_voice_tts_audio(
    session_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Response:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        wav_bytes, audio_sha256 = await _F29_SERVICE.get_session_audio(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F29DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "Content-Disposition": f'attachment; filename="voice-{session_id}.wav"',
            "X-Artifact-SHA256": audio_sha256,
            "Cache-Control": "no-store",
        },
    )


@API_V2_R30_F29_ROUTER.get("/{session_id}/stream", response_model=None)
async def stream_voice_tts_session(
    session_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        record = await _F29_SERVICE.get_session(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F29DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = record["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield (
            f"id: {record['session_id']}-1\n"
            f"event: {EVENT_TYPE}\n"
            f"data: {json.dumps(evt, sort_keys=True)}\n\n"
        )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F29_ROUTER.delete("/{session_id}")
async def delete_voice_tts_session(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F29_SERVICE.delete_session(
            session=session,
            tenant_id=principal.tenant_id,
            session_id=session_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F29DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
