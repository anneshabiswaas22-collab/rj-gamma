"""Layer 3 fail-closed FastAPI v2 router for R30-F28 (R42 LightRAG Multi-Hop Context Enrichment)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch6.r30_f28_lightrag_graph import (
    EVENT_TYPE,
    F28_RATE_LIMITER,
    SCHEMA_VERSION,
    F28DomainError,
    GraphCreateRequest,
    GraphPatchRequest,
    LightRagGraphService,
    Query2HopRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F28_ROUTER = APIRouter(
    prefix="/rj_gamma/r42-lightrag-multi-hop-context-enrichment",
    tags=["R30-F28 LightRAG Graph"],
)
_F28_SERVICE = LightRagGraphService()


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


@API_V2_R30_F28_ROUTER.post("")
async def create_graph(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F28_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for LightRAG Multi-Hop Context Enrichment.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = GraphCreateRequest.model_validate(await request.json())
        result, created = await _F28_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid LightRAG graph payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F28DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F28_ROUTER.get("")
async def list_graphs(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F28_SERVICE.list_graphs(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F28_ROUTER.get("/{graph_id}")
async def get_graph(
    graph_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F28_SERVICE.get_graph(
            session=session,
            tenant_id=principal.tenant_id,
            graph_id=graph_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F28DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F28_ROUTER.patch("/{graph_id}")
async def patch_graph(
    graph_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = GraphPatchRequest.model_validate(await request.json())
        result = await _F28_SERVICE.patch_graph(
            session=session,
            tenant_id=principal.tenant_id,
            graph_id=graph_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid LightRAG graph patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F28DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F28_ROUTER.post("/{graph_id}/query-2hop")
async def query_2hop(
    graph_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F28_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for 2-hop LightRAG graph queries.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        req = Query2HopRequest.model_validate(await request.json())
        result = await _F28_SERVICE.query_2hop(
            session=session,
            tenant_id=principal.tenant_id,
            graph_id=graph_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid 2-hop query payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F28DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F28_ROUTER.get("/{graph_id}/stream", response_model=None)
async def stream_graph(
    graph_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        graph = await _F28_SERVICE.get_graph(
            session=session,
            tenant_id=principal.tenant_id,
            graph_id=graph_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F28DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = graph["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {graph['graph_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F28_ROUTER.delete("/{graph_id}")
async def delete_graph(
    graph_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F28_SERVICE.delete_graph(
            session=session,
            tenant_id=principal.tenant_id,
            graph_id=graph_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F28DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
