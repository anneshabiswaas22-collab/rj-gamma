"""Layer 3 fail-closed FastAPI v2 router for R30-F30 (R34 Neural OCR & R43 Attachment Ingestion)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch6.r30_f30_neural_ocr import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    F30DomainError,
    NeuralOcrProductionService,
    OcrCreateRequest,
    OcrExtractAppendRequest,
    OcrPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F30_SERVICE = NeuralOcrProductionService()

API_V2_R30_F30_ROUTER = APIRouter(
    prefix="/rj_gamma/r34-neural-ocr-r43-attachment-ingestion",
    tags=["R30-F30 Neural OCR & Attachment Ingestion"],
)


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
    )


@API_V2_R30_F30_ROUTER.post("")
async def create_ocr_job(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    if not idempotency_key or not idempotency_key.strip():
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")
    try:
        raw = await request.json()
        req = OcrCreateRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid OCR ingestion payload.", {"error": str(exc)})
    try:
        data, created = await _F30_SERVICE.create_job(
            session, tenant_id=principal.tenant_id, idempotency_key=idempotency_key.strip(), req=req
        )
    except F30DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=201 if created else 200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F30_ROUTER.get("")
async def list_ocr_jobs(request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request, session=session, required_role="viewer"
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F30_SERVICE.list_jobs(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


@API_V2_R30_F30_ROUTER.get("/{job_id}")
async def get_ocr_job(
    job_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request, session=session, required_role="viewer"
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F30_SERVICE.get_job(session, tenant_id=principal.tenant_id, job_id=job_id)
    except F30DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F30_ROUTER.get("/{job_id}/markdown")
async def download_ocr_markdown(job_id: str, request: Request, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(
            request, session=session, required_role="viewer"
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F30_SERVICE.get_job(session, tenant_id=principal.tenant_id, job_id=job_id)
    except F30DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    md_bytes = data["markdown_output"].encode("utf-8")
    digest = hashlib.sha256(md_bytes).hexdigest()
    return Response(
        content=md_bytes,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{job_id}.md"',
            "X-Artifact-SHA256": digest,
            "Cache-Control": "no-store",
        },
    )


@API_V2_R30_F30_ROUTER.patch("/{job_id}")
async def patch_ocr_job(
    job_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        raw = await request.json()
        req = OcrPatchRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid OCR patch payload.", {"error": str(exc)})
    try:
        data = await _F30_SERVICE.patch_job(session, tenant_id=principal.tenant_id, job_id=job_id, req=req)
    except F30DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F30_ROUTER.post("/{job_id}/extract")
async def extract_additional_page(
    job_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        raw = await request.json()
        req = OcrExtractAppendRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid page extraction payload.", {"error": str(exc)})
    try:
        data = await _F30_SERVICE.append_page_extraction(
            session, tenant_id=principal.tenant_id, job_id=job_id, req=req
        )
    except F30DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F30_ROUTER.get("/{job_id}/stream")
async def stream_ocr_job(job_id: str, request: Request, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(
            request, session=session, required_role="viewer"
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F30_SERVICE.get_job(session, tenant_id=principal.tenant_id, job_id=job_id)
    except F30DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(data['cloudevent'])}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@API_V2_R30_F30_ROUTER.delete("/{job_id}")
async def delete_ocr_job(
    job_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F30_SERVICE.delete_job(session, tenant_id=principal.tenant_id, job_id=job_id)
    except F30DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)
