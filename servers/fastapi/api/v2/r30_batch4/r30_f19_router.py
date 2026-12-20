"""Layer 3 fail-closed FastAPI v2 router for R30-F19 (Zero-Friction Importer & Interactive Templates)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch4.r30_f19_onboarding_importer import (
    EVENT_TYPE,
    F19_RATE_LIMITER,
    SCHEMA_VERSION,
    F19DomainError,
    OnboardingAdvanceRequest,
    OnboardingImportCreateRequest,
    OnboardingImporterService,
    OnboardingProgressPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F19_ROUTER = APIRouter(
    prefix="/rj_gamma/zero-friction-importer-interactive-templates",
    tags=["R30-F19 Zero-Friction Importer & Interactive Templates"],
)
_F19_SERVICE = OnboardingImporterService()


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


@API_V2_R30_F19_ROUTER.post("")
async def create_onboarding_import(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F19_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Zero-Friction Importer.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(
            400,
            "R30_MISSING_IDEMPOTENCY_KEY",
            "Idempotency-Key header is required.",
        )

    try:
        req = OnboardingImportCreateRequest.model_validate(await request.json())
        result, created = await _F19_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid onboarding import payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F19DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F19_ROUTER.get("")
async def list_onboarding_progress(
    request: Request,
    response: Response,
    status: str | None = Query(default=None),
    current_stage: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    response.headers["Cache-Control"] = "no-store"
    return await _F19_SERVICE.list_progress(
        session=session,
        tenant_id=principal.tenant_id,
        status_filter=status,
        stage_filter=current_stage,
        limit=limit,
    )


@API_V2_R30_F19_ROUTER.get("/{progress_id}")
async def get_onboarding_progress(
    progress_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
        )
        result = await _F19_SERVICE.get_progress(
            session=session,
            tenant_id=principal.tenant_id,
            progress_id=progress_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F19DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F19_ROUTER.patch("/{progress_id}")
async def patch_onboarding_progress(
    progress_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="editor",
        )
        req = OnboardingProgressPatchRequest.model_validate(await request.json())
        result = await _F19_SERVICE.patch_progress(
            session=session,
            tenant_id=principal.tenant_id,
            progress_id=progress_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid onboarding progress patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F19DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F19_ROUTER.post("/{progress_id}/advance")
async def advance_onboarding_progress(
    progress_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F19_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Zero-Friction Importer.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        req = OnboardingAdvanceRequest.model_validate(await request.json())
        result = await _F19_SERVICE.advance_stage(
            session=session,
            tenant_id=principal.tenant_id,
            progress_id=progress_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid onboarding advance payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F19DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F19_ROUTER.get("/{progress_id}/stream", response_model=None)
async def stream_onboarding_progress(
    progress_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
        )
        record = await _F19_SERVICE.get_progress(
            session=session,
            tenant_id=principal.tenant_id,
            progress_id=progress_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F19DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = record["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield (
            f"id: {record['resource_id']}-v{record['version']}\n"
            f"event: {EVENT_TYPE}\n"
            f"data: {json.dumps(evt, sort_keys=True)}\n\n"
        )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F19_ROUTER.delete("/{progress_id}")
async def delete_onboarding_progress(
    progress_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="admin",
        )
        result = await _F19_SERVICE.delete_progress(
            session=session,
            tenant_id=principal.tenant_id,
            progress_id=progress_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F19DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
