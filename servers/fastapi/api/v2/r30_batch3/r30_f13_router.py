"""Layer 3 fail-closed FastAPI v2 router for R30-F13 (R03 CloudEvents & Durable Workflow Bridge)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch3.r30_f13_workflow_bridge import (
    EVENT_TYPE,
    F13_RATE_LIMITER,
    SCHEMA_VERSION,
    F13DomainError,
    WorkflowBridgeCreateRequest,
    WorkflowBridgePatchRequest,
    WorkflowBridgePollRequest,
    WorkflowBridgeService,
)
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F13_ROUTER = APIRouter(
    prefix="/rj_gamma/r03-cloudevents-durable-workflow-bridge",
    tags=["R30-F13 CloudEvents & Durable Workflow Bridge"],
)
_F13_SERVICE = WorkflowBridgeService()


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


@API_V2_R30_F13_ROUTER.post("")
async def enqueue_workflow_event(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_degradation: str | None = Header(default=None, alias="X-Simulate-Degradation"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F13_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for CloudEvents Workflow Bridge.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = WorkflowBridgeCreateRequest.model_validate(await request.json())
        force_degraded = (x_simulate_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F13_SERVICE.enqueue_or_replay(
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
            "Invalid workflow bridge payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F13DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F13_ROUTER.get("")
async def list_workflow_events(
    request: Request,
    response: Response,
    status: str | None = Query(default=None),
    workflow_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    response.headers["Cache-Control"] = "no-store"
    return await _F13_SERVICE.list_outbox(
        session=session,
        tenant_id=principal.tenant_id,
        status=status,
        workflow_id=workflow_id,
        limit=limit,
    )


@API_V2_R30_F13_ROUTER.get("/{outbox_id}")
async def get_workflow_event(
    outbox_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F13_SERVICE.get_outbox(
            session=session,
            tenant_id=principal.tenant_id,
            outbox_id=outbox_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F13DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F13_ROUTER.patch("/{outbox_id}")
async def patch_workflow_event(
    outbox_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = WorkflowBridgePatchRequest.model_validate(await request.json())
        result = await _F13_SERVICE.patch_outbox(
            session=session,
            tenant_id=principal.tenant_id,
            outbox_id=outbox_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid workflow bridge patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F13DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F13_ROUTER.post("/{outbox_id}/poll")
async def poll_workflow_event(
    outbox_id: str,
    request: Request,
    response: Response,
    x_simulate_degradation: str | None = Header(default=None, alias="X-Simulate-Degradation"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        raw_body = await request.body()
        req = WorkflowBridgePollRequest.model_validate(json.loads(raw_body) if raw_body.strip() else {})
        force_degraded = (x_simulate_degradation or "").strip().lower() in {"1", "true", "yes"}
        result = await _F13_SERVICE.poll_outbox(
            session=session,
            tenant_id=principal.tenant_id,
            outbox_id=outbox_id,
            req=req,
            force_degraded=force_degraded,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except (ValidationError, ValueError) as exc:
        details = (
            {"errors": exc.errors(include_url=False, include_context=False)}
            if isinstance(exc, ValidationError)
            else {"error": str(exc)}
        )
        return _err(422, "R30_VALIDATION_ERROR", "Invalid poll payload.", details)
    except F13DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F13_ROUTER.get("/{outbox_id}/stream", response_model=None)
async def stream_workflow_event(
    outbox_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        record = await _F13_SERVICE.get_outbox(
            session=session,
            tenant_id=principal.tenant_id,
            outbox_id=outbox_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F13DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    bridges = record.get("bridges", [])

    async def _gen() -> AsyncGenerator[str, None]:
        for brg in bridges:
            yield (
                f"id: {record['resource_id']}-{brg['delivery_seq']}\n"
                f"event: {EVENT_TYPE}\n"
                f"data: {json.dumps(brg['cloudevent'], sort_keys=True)}\n\n"
            )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F13_ROUTER.delete("/{outbox_id}")
async def delete_workflow_event(
    outbox_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F13_SERVICE.delete_outbox_cascade(
            session=session,
            tenant_id=principal.tenant_id,
            outbox_id=outbox_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F13DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
