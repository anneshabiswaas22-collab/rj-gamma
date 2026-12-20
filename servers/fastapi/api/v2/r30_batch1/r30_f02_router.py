"""Layer 3 fail-closed FastAPI v2 router for R30-F02 (Prompt/Doc-to-Editable PPTX Engine)."""

from __future__ import annotations

import hashlib
import html
import io
import json
import zipfile
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch1.r30_f02_prompt_pptx import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    F02DomainError,
    PromptToPptxCreateRequest,
    PromptToPptxEngineService,
    PromptToPptxPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from models.sql.r30_f02_prompt_pptx import RjGammaCoreF02State
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F02_ROUTER = APIRouter(
    prefix="/rj_gamma/prompt-doc-to-editable-pptx-engine",
    tags=["R30-F02 Prompt-to-PPTX Engine"],
)
_F02_SERVICE = PromptToPptxEngineService()


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
        headers={"Cache-Control": "no-store"},
    )


def _build_minimal_pptx(title: str, body_text: str) -> bytes:
    safe_title = html.escape(title, quote=True)
    safe_body = html.escape(body_text, quote=True)

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slides/slide1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        "</Types>"
    )
    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )
    presentation_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        '<p:sldSz cx="12192000" cy="6858000"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        "</p:presentation>"
    )
    presentation_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
        'Target="slides/slide1.xml"/>'
        "</Relationships>"
    )
    slide1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        "<p:grpSpPr/>"
        "<p:sp>"
        '<p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="457200" y="457200"/><a:ext cx="11277600" cy="914400"/></a:xfrm></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{safe_title}</a:t></a:r></a:p></p:txBody>"
        "</p:sp>"
        "<p:sp>"
        '<p:nvSpPr><p:cNvPr id="3" name="Content"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="457200" y="1600200"/><a:ext cx="11277600" cy="4572000"/></a:xfrm></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{safe_body}</a:t></a:r></a:p></p:txBody>"
        "</p:sp>"
        "</p:spTree></p:cSld>"
        "</p:sld>"
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", root_rels_xml)
        zf.writestr("ppt/presentation.xml", presentation_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", presentation_rels_xml)
        zf.writestr("ppt/slides/slide1.xml", slide1_xml)
    return buffer.getvalue()


@API_V2_R30_F02_ROUTER.post("")
async def compile_prompt_to_pptx(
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
        req = PromptToPptxCreateRequest.model_validate(await request.json())
        force_degraded = (x_simulate_pool_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F02_SERVICE.compile_or_replay(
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
            "Invalid PPTX compile payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F02DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F02_ROUTER.get("")
async def list_pptx_jobs(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    rows = (
        (
            await session.execute(
                select(RjGammaCoreF02State)
                .where(RjGammaCoreF02State.tenant_id == principal.tenant_id)
                .order_by(RjGammaCoreF02State.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    items = [_F02_SERVICE._serialize(row, cache_hit=False, latency_ms=0.0) for row in rows]
    response.headers["Cache-Control"] = "no-store"
    return {"items": items, "total": len(items)}


@API_V2_R30_F02_ROUTER.get("/usage")
async def get_pptx_usage(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    usage = await _F02_SERVICE.get_tenant_usage(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return usage


@API_V2_R30_F02_ROUTER.get("/{job_id}")
async def get_pptx_job(
    job_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F02_SERVICE.get_job(session=session, tenant_id=principal.tenant_id, job_id=job_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F02DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F02_ROUTER.get("/{job_id}/download")
async def download_pptx_job(
    job_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        job = await _F02_SERVICE.get_job(session=session, tenant_id=principal.tenant_id, job_id=job_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F02DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    spec = job.get("spec") if isinstance(job.get("spec"), dict) else {}
    title = str(spec.get("title") or f"Deck {job_id}")
    body_text = str(spec.get("source_markdown") or "")
    pptx_bytes = _build_minimal_pptx(title=title, body_text=body_text)
    digest = hashlib.sha256(pptx_bytes).hexdigest()

    return Response(
        content=pptx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={
            "Content-Disposition": f'attachment; filename="deck-{job_id}.pptx"',
            "X-Artifact-SHA256": digest,
            "Cache-Control": "no-store",
        },
    )


@API_V2_R30_F02_ROUTER.patch("/{job_id}")
async def patch_pptx_job(
    job_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = PromptToPptxPatchRequest.model_validate(await request.json())
        result = await _F02_SERVICE.patch_job(session=session, tenant_id=principal.tenant_id, job_id=job_id, req=req)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F02DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F02_ROUTER.get("/{job_id}/stream")
async def stream_pptx_job(
    job_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        job = await _F02_SERVICE.get_job(session=session, tenant_id=principal.tenant_id, job_id=job_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F02DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = {
        "event_type": EVENT_TYPE,
        "schema_version": SCHEMA_VERSION,
        "resource_id": job["resource_id"],
        "tenant_id": job["tenant_id"],
        "status": job["status"],
        "audit_checksum": job["audit_checksum"],
        "slide_count": job["blueprint"]["slide_count"],
    }

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {job['resource_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@API_V2_R30_F02_ROUTER.delete("/{job_id}")
async def delete_pptx_job(
    job_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F02_SERVICE.delete_job_preserving_usage(
            session=session,
            tenant_id=principal.tenant_id,
            job_id=job_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F02DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
