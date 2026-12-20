"""Layer 3 fail-closed FastAPI v2 router for R30-F16 (Frozen v1.0 OpenAPI/gRPC & Typed Client SDKs)."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch4.r30_f16_sdk_grants import (
    EVENT_TYPE,
    F16_RATE_LIMITER,
    SCHEMA_VERSION,
    F16DomainError,
    FrozenSdkGrantService,
    SdkGrantCreateRequest,
    SdkGrantPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F16_ROUTER = APIRouter(
    prefix="/rj_gamma/frozen-v1-0-openapi-grpc-typed-client-sdks",
    tags=["R30-F16 Frozen v1.0 OpenAPI/gRPC & Typed Client SDKs"],
)
_F16_SERVICE = FrozenSdkGrantService()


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


@API_V2_R30_F16_ROUTER.post("")
async def create_sdk_grant(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_sdk_degradation: str | None = Header(default=None, alias="X-Simulate-SDK-Degradation"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    t_auth = time.perf_counter()
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F16_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Frozen SDK Grants.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = SdkGrantCreateRequest.model_validate(await request.json())
        force_degraded = (x_simulate_sdk_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F16_SERVICE.create_or_replay(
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
            "Invalid SDK grant payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F16DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    auth_validation_ms = round((time.perf_counter() - t_auth) * 1000.0, 4)
    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["X-Auth-Validation-Ms"] = str(auth_validation_ms)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F16_ROUTER.get("")
async def list_sdk_grants(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    items = await _F16_SERVICE.list_grants(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F16_ROUTER.get("/{grant_id}")
async def get_sdk_grant(
    grant_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F16_SERVICE.get_grant(
            session=session,
            tenant_id=principal.tenant_id,
            grant_id=grant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F16DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F16_ROUTER.patch("/{grant_id}")
async def patch_sdk_grant(
    grant_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = SdkGrantPatchRequest.model_validate(await request.json())
        result = await _F16_SERVICE.patch_grant(
            session=session,
            tenant_id=principal.tenant_id,
            grant_id=grant_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid SDK grant patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F16DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F16_ROUTER.get("/{grant_id}/stream", response_model=None)
async def stream_sdk_grant(
    grant_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        grant = await _F16_SERVICE.get_grant(
            session=session,
            tenant_id=principal.tenant_id,
            grant_id=grant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F16DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = grant["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {grant['grant_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F16_ROUTER.delete("/{grant_id}")
async def delete_sdk_grant(
    grant_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F16_SERVICE.delete_grant_preserving_artifacts(
            session=session,
            tenant_id=principal.tenant_id,
            grant_id=grant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F16DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
