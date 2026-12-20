"""Layer 3 fail-closed FastAPI v2 router for R30-F31 (Air-Gapped Sovereign Docker/Helm Bundle)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch7.r30_f31_sovereign_bundle import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    F31DomainError,
    SovereignBundleService,
    SovereignReconcileRequest,
    SovereignReleaseCreateRequest,
    SovereignReleasePatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F31_SERVICE = SovereignBundleService()

API_V2_R30_F31_ROUTER = APIRouter(
    prefix="/rj_gamma/air-gapped-sovereign-docker-helm-bundle",
    tags=["R30-F31 Sovereign Bundle"],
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


@API_V2_R30_F31_ROUTER.post("")
async def create_sovereign_release(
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
        req = SovereignReleaseCreateRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid sovereign release payload.", {"error": str(exc)})
    try:
        data, created = await _F31_SERVICE.create_release(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idempotency_key.strip(),
            req=req,
        )
    except F31DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(
        status_code=201 if created else 200,
        headers={"Cache-Control": "no-store"},
        content=data,
    )


@API_V2_R30_F31_ROUTER.get("")
async def list_sovereign_releases(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F31_SERVICE.list_releases(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


@API_V2_R30_F31_ROUTER.get("/{release_id}")
async def get_sovereign_release(
    release_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F31_SERVICE.get_release(session, tenant_id=principal.tenant_id, release_id=release_id)
    except F31DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F31_ROUTER.patch("/{release_id}")
async def patch_sovereign_release(
    release_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        raw = await request.json()
        req = SovereignReleasePatchRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid sovereign release patch payload.", {"error": str(exc)})
    try:
        data = await _F31_SERVICE.patch_release(
            session,
            tenant_id=principal.tenant_id,
            release_id=release_id,
            req=req,
        )
    except F31DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F31_ROUTER.post("/{release_id}/reconcile")
async def reconcile_sovereign_release(
    release_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        raw = await request.json()
        req = SovereignReconcileRequest.model_validate(raw)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid reconcile payload.", {"error": str(exc)})
    try:
        data = await _F31_SERVICE.reconcile_release(
            session,
            tenant_id=principal.tenant_id,
            release_id=release_id,
            req=req,
        )
    except F31DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F31_ROUTER.get("/{release_id}/helm-values")
async def download_helm_values_yaml(
    release_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F31_SERVICE.get_release(session, tenant_id=principal.tenant_id, release_id=release_id)
    except F31DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    yaml_bytes = data["helm_values_yaml"].encode("utf-8")
    digest = hashlib.sha256(yaml_bytes).hexdigest()
    return Response(
        content=yaml_bytes,
        media_type="text/yaml; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{release_id}-values.yaml"',
            "X-Artifact-SHA256": digest,
            "Cache-Control": "no-store",
        },
    )


@API_V2_R30_F31_ROUTER.get("/{release_id}/stream")
async def stream_sovereign_release(
    release_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F31_SERVICE.get_release(session, tenant_id=principal.tenant_id, release_id=release_id)
    except F31DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(data['cloudevent'])}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@API_V2_R30_F31_ROUTER.delete("/{release_id}")
async def delete_sovereign_release(
    release_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F31_SERVICE.delete_release(session, tenant_id=principal.tenant_id, release_id=release_id)
    except F31DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)
