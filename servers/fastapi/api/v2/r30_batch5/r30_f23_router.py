"""Layer 3 fail-closed FastAPI v2 router for R30-F23 (R37 Embedded Analytics & Executive Dashboards)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch5.r30_f23_exec_dashboards import (
    EVENT_TYPE,
    F23_RATE_LIMITER,
    SCHEMA_VERSION,
    DashboardCreateRequest,
    DashboardPatchRequest,
    EmbedTokenMintRequest,
    ExecDashboardsService,
    F23DomainError,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F23_ROUTER = APIRouter(
    prefix="/rj_gamma/r37-embedded-analytics-executive-dashboards",
    tags=["R30-F23 R37 Embedded Analytics & Executive Dashboards"],
)
_F23_SERVICE = ExecDashboardsService()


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


@API_V2_R30_F23_ROUTER.post("")
async def create_dashboard(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F23_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Embedded Analytics & Executive Dashboards.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = DashboardCreateRequest.model_validate(await request.json())
        result, created = await _F23_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid executive dashboard payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F23DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F23_ROUTER.get("")
async def list_dashboards(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F23_SERVICE.list_dashboards(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F23_ROUTER.get("/{dashboard_id}")
async def get_dashboard(
    dashboard_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F23_SERVICE.get_dashboard(
            session=session,
            tenant_id=principal.tenant_id,
            dashboard_id=dashboard_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F23DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F23_ROUTER.patch("/{dashboard_id}")
async def patch_dashboard(
    dashboard_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = DashboardPatchRequest.model_validate(await request.json())
        result = await _F23_SERVICE.patch_dashboard(
            session=session,
            tenant_id=principal.tenant_id,
            dashboard_id=dashboard_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid executive dashboard patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F23DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F23_ROUTER.post("/{dashboard_id}/embed-token")
async def mint_embed_token(
    dashboard_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F23_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for embed token minting.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        req = EmbedTokenMintRequest.model_validate(await request.json())
        result = await _F23_SERVICE.mint_embed_token(
            session=session,
            tenant_id=principal.tenant_id,
            dashboard_id=dashboard_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid embed token request payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F23DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F23_ROUTER.get("/{dashboard_id}/stream", response_model=None)
async def stream_dashboard(
    dashboard_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        dash = await _F23_SERVICE.get_dashboard(
            session=session,
            tenant_id=principal.tenant_id,
            dashboard_id=dashboard_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F23DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = dash["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {dash['dashboard_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F23_ROUTER.delete("/{dashboard_id}")
async def delete_dashboard(
    dashboard_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F23_SERVICE.delete_dashboard(
            session=session,
            tenant_id=principal.tenant_id,
            dashboard_id=dashboard_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F23DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
