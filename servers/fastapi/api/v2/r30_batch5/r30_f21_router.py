"""Layer 3 fail-closed FastAPI v2 router for R30-F21 (Edge Caching, Streaming & Latency Optimization)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch5.r30_f21_edge_cache import (
    EVENT_TYPE,
    F21_RATE_LIMITER,
    SCHEMA_VERSION,
    EdgeCachePolicyCreateRequest,
    EdgeCachePolicyPatchRequest,
    EdgeCachePurgeRequest,
    EdgeCacheService,
    F21DomainError,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F21_ROUTER = APIRouter(
    prefix="/rj_gamma/edge-caching-streaming-latency-optimization",
    tags=["R30-F21 Edge Caching, Streaming & Latency Optimization"],
)
_F21_SERVICE = EdgeCacheService()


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


@API_V2_R30_F21_ROUTER.post("")
async def create_policy(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F21_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Edge Cache policy creation.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = EdgeCachePolicyCreateRequest.model_validate(await request.json())
        result, created = await _F21_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid edge cache policy payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F21DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F21_ROUTER.get("")
async def list_policies(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F21_SERVICE.list_policies(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F21_ROUTER.get("/{policy_id}")
async def get_policy(
    policy_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F21_SERVICE.get_policy(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F21DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    response.headers["ETag"] = result["etag"]
    return result


@API_V2_R30_F21_ROUTER.patch("/{policy_id}")
async def patch_policy(
    policy_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = EdgeCachePolicyPatchRequest.model_validate(await request.json())
        result = await _F21_SERVICE.patch_policy(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid edge cache policy patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F21DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    response.headers["ETag"] = result["etag"]
    return result


@API_V2_R30_F21_ROUTER.post("/{policy_id}/purge")
async def purge_policy(
    policy_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F21_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for surrogate-key purge.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        raw_bytes = await request.body()
        payload = json.loads(raw_bytes.decode()) if raw_bytes else {}
        req = EdgeCachePurgeRequest.model_validate(payload)
        result = await _F21_SERVICE.purge_policy(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
            req=req,
        )
    except (ValidationError, json.JSONDecodeError) as exc:
        details = (
            {"errors": exc.errors(include_url=False, include_context=False)}
            if isinstance(exc, ValidationError)
            else {"error": "Invalid JSON body."}
        )
        return _err(422, "R30_VALIDATION_ERROR", "Invalid surrogate-key purge payload.", details)
    except F21DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F21_ROUTER.get("/{policy_id}/stream", response_model=None)
async def stream_policy(
    policy_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        policy = await _F21_SERVICE.get_policy(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F21DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = policy["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {policy['policy_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F21_ROUTER.delete("/{policy_id}")
async def delete_policy(
    policy_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F21_SERVICE.delete_policy(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F21DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
