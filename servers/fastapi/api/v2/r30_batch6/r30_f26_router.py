"""Layer 3 fail-closed FastAPI v2 router for R30-F26 (R25 Branded Email Edge & Inbound Reply Pipe)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch1.r30_runtime_controls import SecretConfigurationError
from core.r30_batch6.r30_f26_email_edge import (
    EVENT_TYPE,
    F26_RATE_LIMITER,
    SCHEMA_VERSION,
    BrandedEmailEdgeService,
    EmailDeliveryCreateRequest,
    EmailDeliveryPatchRequest,
    F26DomainError,
    InboundReplyRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F26_ROUTER = APIRouter(
    prefix="/rj_gamma/r25-branded-email-edge-inbound-reply-pipe",
    tags=["R30-F26 Email Edge"],
)
_F26_SERVICE = BrandedEmailEdgeService()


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


@API_V2_R30_F26_ROUTER.post("")
async def create_delivery(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F26_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for email delivery creation.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = EmailDeliveryCreateRequest.model_validate(await request.json())
        result, created = await _F26_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid email delivery payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except json.JSONDecodeError:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid JSON body.")
    except SecretConfigurationError as exc:
        return _err(500, "R30_CONFIG_ERROR", str(exc))
    except F26DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F26_ROUTER.get("")
async def list_deliveries(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        items = await _F26_SERVICE.list_deliveries(
            session=session,
            tenant_id=principal.tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except SecretConfigurationError as exc:
        return _err(500, "R30_CONFIG_ERROR", str(exc))

    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F26_ROUTER.get("/{delivery_id}")
async def get_delivery(
    delivery_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F26_SERVICE.get_delivery(
            session=session,
            tenant_id=principal.tenant_id,
            delivery_id=delivery_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except SecretConfigurationError as exc:
        return _err(500, "R30_CONFIG_ERROR", str(exc))
    except F26DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F26_ROUTER.patch("/{delivery_id}")
async def patch_delivery(
    delivery_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = EmailDeliveryPatchRequest.model_validate(await request.json())
        result = await _F26_SERVICE.patch_delivery(
            session=session,
            tenant_id=principal.tenant_id,
            delivery_id=delivery_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid email delivery patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except json.JSONDecodeError:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid JSON body.")
    except SecretConfigurationError as exc:
        return _err(500, "R30_CONFIG_ERROR", str(exc))
    except F26DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F26_ROUTER.post("/{delivery_id}/inbound-reply")
async def inbound_reply(
    delivery_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F26_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for inbound reply ingestion.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        req = InboundReplyRequest.model_validate(await request.json())
        result = await _F26_SERVICE.ingest_inbound_reply(
            session=session,
            tenant_id=principal.tenant_id,
            delivery_id=delivery_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid inbound reply payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except json.JSONDecodeError:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid JSON body.")
    except SecretConfigurationError as exc:
        return _err(500, "R30_CONFIG_ERROR", str(exc))
    except F26DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F26_ROUTER.get("/{delivery_id}/stream", response_model=None)
async def stream_delivery(
    delivery_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        delivery = await _F26_SERVICE.get_delivery(
            session=session,
            tenant_id=principal.tenant_id,
            delivery_id=delivery_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except SecretConfigurationError as exc:
        return _err(500, "R30_CONFIG_ERROR", str(exc))
    except F26DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = delivery["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield (
            f"id: {delivery['delivery_id']}-1\n"
            f"event: {EVENT_TYPE}\n"
            f"data: {json.dumps(evt, sort_keys=True)}\n\n"
        )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F26_ROUTER.delete("/{delivery_id}")
async def delete_delivery(
    delivery_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F26_SERVICE.delete_delivery(
            session=session,
            tenant_id=principal.tenant_id,
            delivery_id=delivery_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except SecretConfigurationError as exc:
        return _err(500, "R30_CONFIG_ERROR", str(exc))
    except F26DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
