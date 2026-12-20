"""Layer 3 fail-closed FastAPI v2 router for R30-F25 (R16 Feature Flags & Controlled Rollout SDK)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch5.r30_f25_feature_flags import (
    EVENT_TYPE,
    F25_RATE_LIMITER,
    SCHEMA_VERSION,
    F25DomainError,
    FeatureFlagRolloutService,
    FlagCreateRequest,
    FlagEvaluateRequest,
    FlagPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F25_ROUTER = APIRouter(
    prefix="/rj_gamma/r16-feature-flags-controlled-rollout-sdk",
    tags=["R30-F25 R16 Feature Flags & Controlled Rollout SDK"],
)
_F25_SERVICE = FeatureFlagRolloutService()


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
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
        headers=headers,
    )


@API_V2_R30_F25_ROUTER.post("")
async def create_flag(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_flag_degradation: str | None = Header(default=None, alias="X-Simulate-Flag-Degradation"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F25_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Feature Flags SDK.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = FlagCreateRequest.model_validate(await request.json())
        force_degraded = (x_simulate_flag_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F25_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
            force_degraded=force_degraded,
        )
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid feature flag payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F25DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F25_ROUTER.get("")
async def list_flags(request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    items = await _F25_SERVICE.list_flags(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F25_ROUTER.get("/{flag_id}")
async def get_flag(flag_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F25_SERVICE.get_flag(session=session, tenant_id=principal.tenant_id, flag_id=flag_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F25DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F25_ROUTER.post("/{flag_id}/evaluate")
async def evaluate_flag(flag_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        req = FlagEvaluateRequest.model_validate(await request.json())
        result = await _F25_SERVICE.evaluate_flag(session=session, tenant_id=principal.tenant_id, flag_id=flag_id, req=req)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid evaluate payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F25DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F25_ROUTER.patch("/{flag_id}")
async def patch_flag(flag_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = FlagPatchRequest.model_validate(await request.json())
        result = await _F25_SERVICE.patch_flag(session=session, tenant_id=principal.tenant_id, flag_id=flag_id, req=req)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid feature flag patch payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F25DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F25_ROUTER.get("/{flag_id}/stream", response_model=None)
async def stream_flag(flag_id: str, request: Request, session: AsyncSession = _SESSION_DEP) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        flag = await _F25_SERVICE.get_flag(session=session, tenant_id=principal.tenant_id, flag_id=flag_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F25DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = flag["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {flag['flag_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@API_V2_R30_F25_ROUTER.delete("/{flag_id}")
async def delete_flag(flag_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F25_SERVICE.delete_flag_preserving_evaluations(session=session, tenant_id=principal.tenant_id, flag_id=flag_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F25DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
