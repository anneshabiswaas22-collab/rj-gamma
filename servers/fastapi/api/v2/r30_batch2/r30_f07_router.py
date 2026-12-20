"""Layer 3 fail-closed FastAPI v2 router for R30-F07 (Interactive Web Deck & Viewer Analytics)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch2.r30_f07_web_deck import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    DeliveryStatus,
    F07DomainError,
    InteractiveWebDeckService,
    WebDeckCreateRequest,
    WebDeckPatchRequest,
    WebhookDispatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F07_ROUTER = APIRouter(
    prefix="/rj_gamma/interactive-web-deck-viewer-analytics",
    tags=["R30-F07 Interactive Web Deck & Viewer Analytics"],
)
_F07_SERVICE = InteractiveWebDeckService()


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


def _validation_error_response(exc: ValidationError, default_message: str) -> JSONResponse:
    code = "R30_SSRF_BLOCKED" if "R30_SSRF_BLOCKED" in str(exc) else "R30_VALIDATION_ERROR"
    return _err(
        422,
        code,
        default_message,
        {"errors": exc.errors(include_url=False, include_context=False)},
    )


@API_V2_R30_F07_ROUTER.post("")
async def create_web_deck(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_pool_degradation: str | None = Header(default=None, alias="X-Simulate-Pool-Degradation"),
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
        req = WebDeckCreateRequest.model_validate(raw)
        force_degraded = (x_simulate_pool_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F07_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
            force_degraded=force_degraded,
        )
    except json.JSONDecodeError:
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")
    except ValidationError as exc:
        return _validation_error_response(exc, "Web deck request validation failed.")
    except F07DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F07_ROUTER.get("")
async def list_web_decks(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F07_SERVICE.list_decks(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {
        "schema_version": SCHEMA_VERSION,
        "tenant_id": principal.tenant_id,
        "items": items,
        "count": len(items),
    }


@API_V2_R30_F07_ROUTER.get("/{deck_id}")
async def get_web_deck(
    deck_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F07_SERVICE.get_deck(
            session=session,
            tenant_id=principal.tenant_id,
            deck_id=deck_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F07DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F07_ROUTER.patch("/{deck_id}")
async def patch_web_deck(
    deck_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        raw = await request.json()
        req = WebDeckPatchRequest.model_validate(raw)
        result = await _F07_SERVICE.patch_deck(
            session=session,
            tenant_id=principal.tenant_id,
            deck_id=deck_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except json.JSONDecodeError:
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")
    except ValidationError as exc:
        return _validation_error_response(exc, "Invalid web deck patch payload.")
    except F07DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F07_ROUTER.post("/{deck_id}/dispatch")
async def dispatch_web_deck_event(
    deck_id: str,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_pool_degradation: str | None = Header(default=None, alias="X-Simulate-Pool-Degradation"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        raw = await request.json()
        req = WebhookDispatchRequest.model_validate(raw)
    except json.JSONDecodeError:
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")
    except ValidationError as exc:
        return _validation_error_response(exc, "Invalid webhook dispatch payload.")

    delivery_key = (req.delivery_key or idempotency_key or "").strip()
    if not delivery_key:
        return _err(
            400,
            "R30_MISSING_DELIVERY_KEY",
            "Idempotency-Key header or delivery_key field is required for dispatch.",
        )

    try:
        force_degraded = (x_simulate_pool_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F07_SERVICE.dispatch_analytics_event(
            session=session,
            tenant_id=principal.tenant_id,
            deck_id=deck_id,
            delivery_key=delivery_key,
            req=req,
            force_degraded=force_degraded,
        )
    except F07DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    if result["status"] == DeliveryStatus.CIRCUIT_OPEN.value:
        return JSONResponse(
            status_code=503,
            content=result,
            headers={
                "Cache-Control": "no-store",
                "Retry-After": str(max(1, int(result.get("retry_delay_seconds", 1)))),
                "X-Idempotent-Replayed": "false" if created else "true",
            },
        )

    response.status_code = 201 if created and result["status"] == DeliveryStatus.DELIVERED.value else 200
    if result["status"] == DeliveryStatus.RETRY_SCHEDULED.value:
        response.status_code = 202
    response.headers["X-Idempotent-Replayed"] = "true" if result.get("replayed") else "false"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F07_ROUTER.get("/{deck_id}/stream", response_model=None)
async def stream_web_deck_events(
    deck_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        events = await _F07_SERVICE.get_stream_events(
            session=session,
            tenant_id=principal.tenant_id,
            deck_id=deck_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F07DomainError as exc:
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


@API_V2_R30_F07_ROUTER.delete("/{deck_id}")
async def delete_web_deck(
    deck_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F07_SERVICE.delete_deck_cascading(
            session=session,
            tenant_id=principal.tenant_id,
            deck_id=deck_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F07DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
