"""Layer 3 fail-closed FastAPI v2 router for R30-F14 (R24 Hybrid Lexical-Vector Search Adapter)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch3.r30_f14_hybrid_search import (
    EVENT_TYPE,
    F14_RATE_LIMITER,
    SCHEMA_VERSION,
    F14DomainError,
    HybridCheckpointCreateRequest,
    HybridCheckpointPatchRequest,
    HybridQueryRequest,
    HybridSearchAdapterService,
)
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F14_ROUTER = APIRouter(
    prefix="/rj_gamma/r24-hybrid-lexical-vector-search-adapter",
    tags=["R30-F14 Hybrid Lexical-Vector Search Adapter"],
)
_F14_SERVICE = HybridSearchAdapterService()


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


def _is_truthy_header(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


@API_V2_R30_F14_ROUTER.post("")
async def create_search_checkpoint(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_vector_degradation: str | None = Header(
        default=None,
        alias="X-Simulate-Vector-Degradation",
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

    decision = F14_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Hybrid Search Adapter.",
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
        req = HybridCheckpointCreateRequest.model_validate(await request.json())
        result, created = await _F14_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
            force_degraded=_is_truthy_header(x_simulate_vector_degradation),
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid hybrid search checkpoint payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F14DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F14_ROUTER.get("")
async def list_search_checkpoints(
    request: Request,
    response: Response,
    status: str | None = Query(default=None),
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
    return await _F14_SERVICE.list_checkpoints(
        session=session,
        tenant_id=principal.tenant_id,
        status_filter=status,
        limit=limit,
    )


@API_V2_R30_F14_ROUTER.get("/{checkpoint_id}")
async def get_search_checkpoint(
    checkpoint_id: str,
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
        result = await _F14_SERVICE.get_checkpoint(
            session=session,
            tenant_id=principal.tenant_id,
            checkpoint_id=checkpoint_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F14DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F14_ROUTER.patch("/{checkpoint_id}")
async def patch_search_checkpoint(
    checkpoint_id: str,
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
        req = HybridCheckpointPatchRequest.model_validate(await request.json())
        result = await _F14_SERVICE.patch_checkpoint(
            session=session,
            tenant_id=principal.tenant_id,
            checkpoint_id=checkpoint_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid hybrid search patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F14DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F14_ROUTER.post("/{checkpoint_id}/query")
async def query_search_checkpoint(
    checkpoint_id: str,
    request: Request,
    response: Response,
    x_simulate_vector_degradation: str | None = Header(
        default=None,
        alias="X-Simulate-Vector-Degradation",
    ),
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

    decision = F14_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Hybrid Search Adapter.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        req = HybridQueryRequest.model_validate(await request.json())
        result = await _F14_SERVICE.execute_query(
            session=session,
            tenant_id=principal.tenant_id,
            checkpoint_id=checkpoint_id,
            req=req,
            force_degraded=_is_truthy_header(x_simulate_vector_degradation),
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid hybrid search query payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F14DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F14_ROUTER.get("/{checkpoint_id}/stream", response_model=None)
async def stream_search_checkpoint(
    checkpoint_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
        )
        checkpoint = await _F14_SERVICE.get_checkpoint(
            session=session,
            tenant_id=principal.tenant_id,
            checkpoint_id=checkpoint_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F14DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = checkpoint["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield (
            f"id: {checkpoint['resource_id']}-v{checkpoint['version']}\n"
            f"event: {EVENT_TYPE}\n"
            f"data: {json.dumps(evt, sort_keys=True)}\n\n"
        )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F14_ROUTER.delete("/{checkpoint_id}")
async def delete_search_checkpoint(
    checkpoint_id: str,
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
        result = await _F14_SERVICE.delete_checkpoint(
            session=session,
            tenant_id=principal.tenant_id,
            checkpoint_id=checkpoint_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F14DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
