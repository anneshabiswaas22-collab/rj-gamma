"""Layer 3 fail-closed FastAPI v2 router for R30-F33 (Full i18n, RTL & Regional Compliance Pack)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch7.r30_f33_i18n_rtl import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    F33DomainError,
    I18nBundleCreateRequest,
    I18nBundlePatchRequest,
    I18nRtlComplianceService,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F33_SERVICE = I18nRtlComplianceService()

API_V2_R30_F33_ROUTER = APIRouter(
    prefix="/rj_gamma/full-i18n-rtl-regional-compliance-pack",
    tags=["R30-F33 i18n & RTL"],
)


def _err(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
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


@API_V2_R30_F33_ROUTER.post("")
async def create_i18n_bundle(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)

    if not idempotency_key or not idempotency_key.strip():
        return _err(
            400,
            "R30_MISSING_IDEMPOTENCY_KEY",
            "Idempotency-Key header is required.",
        )

    try:
        raw = await request.json()
        req = I18nBundleCreateRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid i18n bundle payload.",
            {"error": str(exc)},
        )

    try:
        data, created = await _F33_SERVICE.create_bundle(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idempotency_key.strip(),
            req=req,
        )
    except F33DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    return JSONResponse(
        status_code=201 if created else 200,
        headers={"Cache-Control": "no-store"},
        content=data,
    )


@API_V2_R30_F33_ROUTER.get("")
async def list_i18n_bundles(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="viewer",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)

    items = await _F33_SERVICE.list_bundles(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


@API_V2_R30_F33_ROUTER.get("/{bundle_id}")
async def get_i18n_bundle(
    bundle_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="viewer",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)

    try:
        data = await _F33_SERVICE.get_bundle(
            session,
            tenant_id=principal.tenant_id,
            bundle_id=bundle_id,
        )
    except F33DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content=data,
    )


@API_V2_R30_F33_ROUTER.patch("/{bundle_id}")
async def patch_i18n_bundle(
    bundle_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)

    try:
        raw = await request.json()
        req = I18nBundlePatchRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid i18n bundle patch payload.",
            {"error": str(exc)},
        )

    try:
        data = await _F33_SERVICE.patch_bundle(
            session,
            tenant_id=principal.tenant_id,
            bundle_id=bundle_id,
            req=req,
        )
    except F33DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content=data,
    )


@API_V2_R30_F33_ROUTER.get("/{bundle_id}/bundle")
async def download_i18n_bundle(
    bundle_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="viewer",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)

    try:
        gz_bytes, digest, filename = await _F33_SERVICE.build_bundle_download(
            session,
            tenant_id=principal.tenant_id,
            bundle_id=bundle_id,
        )
    except F33DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    return Response(
        content=gz_bytes,
        media_type="application/gzip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Artifact-SHA256": digest,
            "Cache-Control": "no-store",
        },
    )


@API_V2_R30_F33_ROUTER.get("/{bundle_id}/stream")
async def stream_i18n_bundle(
    bundle_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="viewer",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)

    try:
        data = await _F33_SERVICE.get_bundle(
            session,
            tenant_id=principal.tenant_id,
            bundle_id=bundle_id,
        )
    except F33DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(data['cloudevent'])}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@API_V2_R30_F33_ROUTER.delete("/{bundle_id}")
async def delete_i18n_bundle(
    bundle_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(
            request,
            session=session,
            required_role="editor",
        )
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)

    try:
        data = await _F33_SERVICE.delete_bundle(
            session,
            tenant_id=principal.tenant_id,
            bundle_id=bundle_id,
        )
    except F33DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content=data,
    )
