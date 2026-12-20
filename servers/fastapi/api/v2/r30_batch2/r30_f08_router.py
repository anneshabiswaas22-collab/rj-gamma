"""Layer 3 fail-closed FastAPI v2 router for R30-F08 (Enterprise Template Governance R22)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch2.r30_f08_template_gov import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    EnterpriseTemplateGovService,
    F08DomainError,
    TemplateGovernanceCreateRequest,
    TemplateGovernanceUpdateRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F08_ROUTER = APIRouter(
    prefix="/rj_gamma/enterprise-template-governance-r22",
    tags=["R30-F08 Enterprise Template Governance R22"],
)
_F08_SERVICE = EnterpriseTemplateGovService()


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


@API_V2_R30_F08_ROUTER.post("")
async def create_template_governance(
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
    except (json.JSONDecodeError, ValueError):
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")

    try:
        req = TemplateGovernanceCreateRequest.model_validate(raw)
        force_degraded = (x_simulate_pool_degradation or "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        result, created = await _F08_SERVICE.create_or_replay(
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
    except F08DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F08_ROUTER.get("")
async def list_template_governance(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F08_SERVICE.list_templates(
        session=session,
        tenant_id=principal.tenant_id,
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "schema_version": SCHEMA_VERSION,
        "tenant_id": principal.tenant_id,
        "items": items,
        "count": len(items),
    }


@API_V2_R30_F08_ROUTER.get("/{template_id}")
async def get_template_governance(
    template_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F08_SERVICE.get_template(
            session=session,
            tenant_id=principal.tenant_id,
            template_id=template_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F08DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F08_ROUTER.patch("/{template_id}")
async def update_template_governance(
    template_id: str,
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
    except (json.JSONDecodeError, ValueError):
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")

    try:
        req = TemplateGovernanceUpdateRequest.model_validate(raw)
        result = await _F08_SERVICE.update_template(
            session=session,
            tenant_id=principal.tenant_id,
            template_id=template_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid governance update payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F08DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F08_ROUTER.get("/{template_id}/stream", response_model=None)
async def stream_template_governance(
    template_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        events = await _F08_SERVICE.build_stream_events(
            session=session,
            tenant_id=principal.tenant_id,
            template_id=template_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F08DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        for evt in events:
            yield (
                f"id: {evt['id']}\n"
                f"event: {EVENT_TYPE}\n"
                f"data: {json.dumps(evt, sort_keys=True, separators=(',', ':'))}\n\n"
            )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@API_V2_R30_F08_ROUTER.delete("/{template_id}")
async def delete_template_governance(
    template_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F08_SERVICE.delete_template_cascading(
            session=session,
            tenant_id=principal.tenant_id,
            template_id=template_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F08DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
