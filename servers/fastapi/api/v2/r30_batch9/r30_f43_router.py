"""Layer 3 fail-closed FastAPI v2 router for R30-F43 (Evidence-Anchored Citation & Fact-Guard)."""

from __future__ import annotations

from typing import Any

from core.r30_batch9.r30_f43_citation_fact_guard import (
    SCHEMA_VERSION,
    CitationCreateRequest,
    CitationFactGuardService,
    CitationPatchRequest,
    F43DomainError,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_SERVICE = CitationFactGuardService()

router = APIRouter(tags=["R30-F43 Citation & Fact-Guard"])

PRIMARY_PREFIX = "/api/v2/rj_gamma/evidence-anchored-citation-fact-guard"
ALIAS_PREFIX = "/api/v2/rj_gamma/f43/citations"


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={
            "schema_version": SCHEMA_VERSION,
            "code": code,
            "message": message,
            "details": details or {},
        },
    )


async def _handle_create(
    request: Request,
    response: Response,
    idempotency_key: str | None,
    session: AsyncSession,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    if not idempotency_key or not idempotency_key.strip():
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")
    try:
        req = CitationCreateRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid citation payload.", {"error": str(exc)})
    try:
        data, created = await _SERVICE.create_citation(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            idempotency_key=idempotency_key.strip(),
            req=req,
        )
    except F43DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(
        status_code=201 if created else 200,
        headers={"Cache-Control": "no-store"},
        content=data,
    )


async def _handle_list(request: Request, response: Response, session: AsyncSession) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _SERVICE.list_citations(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


async def _handle_stream(request: Request, response: Response, session: AsyncSession) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    return StreamingResponse(
        _SERVICE.stream_events(session, tenant_id=principal.tenant_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _handle_get(item_id: str, request: Request, response: Response, session: AsyncSession) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _SERVICE.get_citation(session, tenant_id=principal.tenant_id, citation_id=item_id)
    except F43DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


async def _handle_patch(item_id: str, request: Request, response: Response, session: AsyncSession) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        req = CitationPatchRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid citation patch payload.", {"error": str(exc)})
    try:
        data = await _SERVICE.patch_citation(
            session,
            tenant_id=principal.tenant_id,
            citation_id=item_id,
            req=req,
        )
    except F43DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


async def _handle_delete(item_id: str, request: Request, response: Response, session: AsyncSession) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _SERVICE.delete_citation(session, tenant_id=principal.tenant_id, citation_id=item_id)
    except F43DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


for _prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
    @router.post(_prefix)
    async def _create_citation(
        request: Request,
        response: Response,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        return await _handle_create(request, response, idempotency_key, session)

    @router.get(_prefix)
    async def _list_citations(
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        return await _handle_list(request, response, session)

    @router.get(f"{_prefix}/events/stream")
    async def _stream_citations(
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        return await _handle_stream(request, response, session)

    @router.get(f"{_prefix}/{{item_id}}")
    async def _get_citation(
        item_id: str,
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        return await _handle_get(item_id, request, response, session)

    @router.patch(f"{_prefix}/{{item_id}}")
    async def _patch_citation(
        item_id: str,
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        return await _handle_patch(item_id, request, response, session)

    @router.delete(f"{_prefix}/{{item_id}}")
    async def _delete_citation(
        item_id: str,
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        return await _handle_delete(item_id, request, response, session)
