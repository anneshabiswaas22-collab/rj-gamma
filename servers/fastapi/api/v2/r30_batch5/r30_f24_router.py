"""Layer 3 fail-closed FastAPI v2 router for R30-F24 (R01 Deterministic PDF & Branded Report Export)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch5.r30_f24_pdf_export import (
    EVENT_TYPE,
    F24_RATE_LIMITER,
    SCHEMA_VERSION,
    F24DomainError,
    PdfExportCreateRequest,
    PdfExportPatchRequest,
    PdfExportService,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F24_ROUTER = APIRouter(
    prefix="/rj_gamma/r01-deterministic-pdf-branded-report-export",
    tags=["R30-F24 R01 Deterministic PDF & Branded Report Export"],
)
_F24_SERVICE = PdfExportService()


def _pdf_escape(text: str) -> str:
    """Escape text for a PDF literal string using latin-1 safe characters."""
    safe = text.replace("\r", " ").replace("\n", " ")
    safe = safe.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_deterministic_pdf(job: dict[str, Any]) -> bytes:
    """Build a valid deterministic %PDF-1.4 document using only Python stdlib."""
    title = _pdf_escape(str(job.get("report_title") or "Untitled Report"))
    job_id = _pdf_escape(str(job.get("job_id") or ""))
    tenant_id = _pdf_escape(str(job.get("tenant_id") or ""))
    pdf_standard = _pdf_escape(str(job.get("pdf_standard") or "PDF/A-2b"))
    status = _pdf_escape(str(job.get("status") or ""))
    version = _pdf_escape(str(job.get("version") or 1))
    page_count = _pdf_escape(str(job.get("page_count") or 1))

    content = (
        "BT\n"
        "/F1 18 Tf\n"
        "72 720 Td\n"
        f"({title}) Tj\n"
        "/F1 11 Tf\n"
        "0 -28 Td\n"
        f"(Job ID: {job_id}) Tj\n"
        "0 -18 Td\n"
        f"(Tenant ID: {tenant_id}) Tj\n"
        "0 -18 Td\n"
        f"(Standard: {pdf_standard}) Tj\n"
        "0 -18 Td\n"
        f"(Status: {status} | Version: {version} | Pages: {page_count}) Tj\n"
        "ET\n"
    ).encode("latin-1", errors="replace")

    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n"
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\n"
            b"endobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(content)} >>\nstream\n".encode("ascii")
            + content
            + b"endstream\nendobj\n"
        ),
    ]

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)

    xref_offset = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    out.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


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


@API_V2_R30_F24_ROUTER.post("")
async def create_export_job(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F24_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for PDF export jobs.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = PdfExportCreateRequest.model_validate(await request.json())
        result, created = await _F24_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid PDF export job payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F24DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F24_ROUTER.get("")
async def list_export_jobs(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F24_SERVICE.list_jobs(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F24_ROUTER.get("/{job_id}")
async def get_export_job(
    job_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F24_SERVICE.get_job(
            session=session,
            tenant_id=principal.tenant_id,
            job_id=job_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F24DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F24_ROUTER.get("/{job_id}/download", response_model=None)
async def download_export_job(
    job_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Response:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        job = await _F24_SERVICE.get_job(
            session=session,
            tenant_id=principal.tenant_id,
            job_id=job_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F24DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    pdf_bytes = _build_deterministic_pdf(job)
    digest = hashlib.sha256(pdf_bytes).hexdigest()
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="report-{job_id}.pdf"',
            "X-Artifact-SHA256": digest,
            "Cache-Control": "no-store",
        },
    )


@API_V2_R30_F24_ROUTER.patch("/{job_id}")
async def patch_export_job(
    job_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = PdfExportPatchRequest.model_validate(await request.json())
        result = await _F24_SERVICE.patch_job(
            session=session,
            tenant_id=principal.tenant_id,
            job_id=job_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid PDF export job patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F24DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F24_ROUTER.post("/{job_id}/render")
async def render_export_job(
    job_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F24_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for PDF rendering.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        result = await _F24_SERVICE.render_job(
            session=session,
            tenant_id=principal.tenant_id,
            job_id=job_id,
        )
    except F24DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F24_ROUTER.get("/{job_id}/stream", response_model=None)
async def stream_export_job(
    job_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        job = await _F24_SERVICE.get_job(
            session=session,
            tenant_id=principal.tenant_id,
            job_id=job_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F24DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = job["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {job['job_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F24_ROUTER.delete("/{job_id}")
async def delete_export_job(
    job_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F24_SERVICE.delete_job(
            session=session,
            tenant_id=principal.tenant_id,
            job_id=job_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F24DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
