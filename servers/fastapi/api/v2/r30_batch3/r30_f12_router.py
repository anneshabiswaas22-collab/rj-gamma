"""Layer 3 fail-closed FastAPI v2 router for R30-F12 (Typed MCP Server & Tool-Schema Contract)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch3.r30_f12_mcp_server import (
    EVENT_TYPE,
    F12_RATE_LIMITER,
    SCHEMA_VERSION,
    F12DomainError,
    McpApprovalDecisionRequest,
    McpInvocationPatchRequest,
    McpInvokeRequest,
    TypedMcpGatewayService,
)
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F12_ROUTER = APIRouter(
    prefix="/rj_gamma/typed-mcp-server-tool-schema-contract",
    tags=["R30-F12 Typed MCP Server & Tool-Schema Contract"],
)
_F12_SERVICE = TypedMcpGatewayService()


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


@API_V2_R30_F12_ROUTER.post("")
async def invoke_mcp_tool(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_mcp_capability_token: str | None = Header(default=None, alias="X-MCP-Capability-Token"),
    x_simulate_policy_degradation: str | None = Header(
        default=None,
        alias="X-Simulate-Policy-Degradation",
    ),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F12_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Typed MCP Gateway.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = McpInvokeRequest.model_validate(await request.json())
        force_degraded = (x_simulate_policy_degradation or "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        result, created = await _F12_SERVICE.invoke_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            idempotency_key=idem,
            req=req,
            header_capability_token=x_mcp_capability_token,
            force_degraded=force_degraded,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid MCP invocation payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F12DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F12_ROUTER.get("")
async def list_mcp_invocations(
    request: Request,
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    response.headers["Cache-Control"] = "no-store"
    return await _F12_SERVICE.list_invocations(
        session=session,
        tenant_id=principal.tenant_id,
        limit=limit,
    )


@API_V2_R30_F12_ROUTER.get("/{invocation_id}")
async def get_mcp_invocation(
    invocation_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F12_SERVICE.get_invocation(
            session=session,
            tenant_id=principal.tenant_id,
            invocation_id=invocation_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F12DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F12_ROUTER.patch("/{invocation_id}")
async def patch_mcp_invocation(
    invocation_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = McpInvocationPatchRequest.model_validate(await request.json())
        result = await _F12_SERVICE.patch_invocation(
            session=session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            invocation_id=invocation_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid MCP patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F12DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F12_ROUTER.post("/{invocation_id}/approve")
async def approve_mcp_invocation(
    invocation_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        req = McpApprovalDecisionRequest.model_validate(await request.json())
        result = await _F12_SERVICE.transition_approval(
            session=session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            invocation_id=invocation_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid HITL approval payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F12DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F12_ROUTER.get("/{invocation_id}/stream", response_model=None)
async def stream_mcp_invocation(
    invocation_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        invocation = await _F12_SERVICE.get_invocation(
            session=session,
            tenant_id=principal.tenant_id,
            invocation_id=invocation_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F12DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = invocation["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield (
            f"id: {invocation['resource_id']}-{invocation['version']}\n"
            f"event: {EVENT_TYPE}\n"
            f"data: {json.dumps(evt, sort_keys=True)}\n\n"
        )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F12_ROUTER.delete("/{invocation_id}")
async def delete_mcp_invocation(
    invocation_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F12_SERVICE.delete_invocation(
            session=session,
            tenant_id=principal.tenant_id,
            invocation_id=invocation_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F12DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
