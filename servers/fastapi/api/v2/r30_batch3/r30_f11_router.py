"""Layer 3 fail-closed FastAPI v2 router for R30-F11 (R07 Telemetry, Error & Usage Metering Hook)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch3.r30_f11_telemetry import (
    EVENT_TYPE,
    F11_RATE_LIMITER,
    SCHEMA_VERSION,
    F11DomainError,
    TelemetryMeteringService,
    TelemetryWindowCreateRequest,
    TelemetryWindowPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F11_ROUTER = APIRouter(
    prefix="/rj_gamma/r07-telemetry-error-usage-metering-hook",
    tags=["R30-F11 Telemetry, Error & Usage Metering Hook"],
)
_F11_SERVICE = TelemetryMeteringService()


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


@API_V2_R30_F11_ROUTER.post("")
async def create_telemetry_window(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_collector_degradation: str | None = Header(
        default=None,
        alias="X-Simulate-Collector-Degradation",
    ),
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

    decision = F11_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for telemetry metering hook.",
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
        req = TelemetryWindowCreateRequest.model_validate(await request.json())
        force_degraded = (x_simulate_collector_degradation or "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        result, created = await _F11_SERVICE.ingest_or_replay(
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
            "Invalid telemetry window payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F11DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F11_ROUTER.get("")
async def list_telemetry_windows(
    request: Request,
    response: Response,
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
    return await _F11_SERVICE.list_windows(
        session=session,
        tenant_id=principal.tenant_id,
        limit=limit,
    )


@API_V2_R30_F11_ROUTER.get("/{window_id}")
async def get_telemetry_window(
    window_id: str,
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
        result = await _F11_SERVICE.get_window(
            session=session,
            tenant_id=principal.tenant_id,
            window_id=window_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F11DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F11_ROUTER.patch("/{window_id}")
async def patch_telemetry_window(
    window_id: str,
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
        req = TelemetryWindowPatchRequest.model_validate(await request.json())
        result = await _F11_SERVICE.patch_window(
            session=session,
            tenant_id=principal.tenant_id,
            window_id=window_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid telemetry window patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F11DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F11_ROUTER.get("/{window_id}/stream", response_model=None)
async def stream_telemetry_window(
    window_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
        )
        window = await _F11_SERVICE.get_window(
            session=session,
            tenant_id=principal.tenant_id,
            window_id=window_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F11DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = window["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield (
            f"id: {window['resource_id']}-1\n"
            f"event: {EVENT_TYPE}\n"
            f"data: {json.dumps(evt, sort_keys=True)}\n\n"
        )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F11_ROUTER.delete("/{window_id}")
async def delete_telemetry_window(
    window_id: str,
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
        result = await _F11_SERVICE.delete_window_cascade(
            session=session,
            tenant_id=principal.tenant_id,
            window_id=window_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F11DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
