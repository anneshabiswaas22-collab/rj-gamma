"""Layer 3 fail-closed FastAPI v2 router for R30-F20 (Stripe/Usage Metering & Self-Serve Billing)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch4.r30_f20_billing_metering import (
    EVENT_TYPE,
    F20_RATE_LIMITER,
    SCHEMA_VERSION,
    BillingMeteringService,
    EntitlementCreateRequest,
    EntitlementPatchRequest,
    F20DomainError,
    UsageRecordRequest,
)
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F20_ROUTER = APIRouter(
    prefix="/rj_gamma/stripe-usage-metering-self-serve-billing",
    tags=["R30-F20 Stripe/Usage Metering & Self-Serve Billing"],
)
_F20_SERVICE = BillingMeteringService()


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


@API_V2_R30_F20_ROUTER.post("")
async def create_entitlement(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F20_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Billing & Usage Metering.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = EntitlementCreateRequest.model_validate(await request.json())
        result, created = await _F20_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid billing entitlement payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F20DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F20_ROUTER.get("")
async def list_entitlements(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    items = await _F20_SERVICE.list_entitlements(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F20_ROUTER.get("/{entitlement_id}")
async def get_entitlement(
    entitlement_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F20_SERVICE.get_entitlement(
            session=session,
            tenant_id=principal.tenant_id,
            entitlement_id=entitlement_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F20DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F20_ROUTER.patch("/{entitlement_id}")
async def patch_entitlement(
    entitlement_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = EntitlementPatchRequest.model_validate(await request.json())
        result = await _F20_SERVICE.patch_entitlement(
            session=session,
            tenant_id=principal.tenant_id,
            entitlement_id=entitlement_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid billing entitlement patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F20DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F20_ROUTER.post("/{entitlement_id}/record-usage")
async def record_usage(
    entitlement_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F20_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for usage recording.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    raw_bytes = await request.body()
    try:
        req = UsageRecordRequest.model_validate(json.loads(raw_bytes.decode()))
        result, created = await _F20_SERVICE.record_usage(
            session=session,
            tenant_id=principal.tenant_id,
            entitlement_id=entitlement_id,
            req=req,
            raw_body_bytes=raw_bytes,
        )
    except (ValidationError, json.JSONDecodeError) as exc:
        details = (
            {"errors": exc.errors(include_url=False, include_context=False)}
            if isinstance(exc, ValidationError)
            else {"error": "Invalid JSON body."}
        )
        return _err(422, "R30_VALIDATION_ERROR", "Invalid usage record payload.", details)
    except F20DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F20_ROUTER.get("/{entitlement_id}/usage")
async def get_usage(
    entitlement_id: str,
    request: Request,
    response: Response,
    window_start: str | None = Query(default=None),
    window_end: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F20_SERVICE.get_usage_summary(
            session=session,
            tenant_id=principal.tenant_id,
            entitlement_id=entitlement_id,
            window_start=window_start,
            window_end=window_end,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F20DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F20_ROUTER.get("/{entitlement_id}/stream", response_model=None)
async def stream_entitlement(
    entitlement_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        ent = await _F20_SERVICE.get_entitlement(
            session=session,
            tenant_id=principal.tenant_id,
            entitlement_id=entitlement_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F20DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = ent["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {ent['entitlement_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F20_ROUTER.delete("/{entitlement_id}")
async def delete_entitlement(
    entitlement_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F20_SERVICE.delete_entitlement_preserving_ledger(
            session=session,
            tenant_id=principal.tenant_id,
            entitlement_id=entitlement_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F20DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
