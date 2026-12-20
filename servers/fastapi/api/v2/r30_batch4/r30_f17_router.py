"""Layer 3 fail-closed FastAPI v2 router for R30-F17 (Postgres/Object-Store Partitioning & Backup)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch4.r30_f17_storage_partition import (
    EVENT_TYPE,
    F17_RATE_LIMITER,
    SCHEMA_VERSION,
    BackupManifestRequest,
    F17DomainError,
    PartitionCatalogPatchRequest,
    PartitionCatalogRequest,
    StoragePartitionBackupService,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F17_ROUTER = APIRouter(
    prefix="/rj_gamma/postgres-object-store-partitioning-backup",
    tags=["R30-F17 Postgres/Object-Store Partitioning & Backup"],
)
_F17_SERVICE = StoragePartitionBackupService()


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


@API_V2_R30_F17_ROUTER.post("")
async def create_partition_catalog(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_storage_degradation: str | None = Header(
        default=None, alias="X-Simulate-Storage-Degradation"
    ),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F17_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Storage Partitioning & Backup.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = PartitionCatalogRequest.model_validate(await request.json())
        force_degraded = (x_simulate_storage_degradation or "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        result, created = await _F17_SERVICE.create_or_replay(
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
            "Invalid partition catalog payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F17DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F17_ROUTER.get("")
async def list_partition_catalogs(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await _F17_SERVICE.list_catalogs(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F17_ROUTER.get("/{catalog_id}")
async def get_partition_catalog(
    catalog_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F17_SERVICE.get_catalog(
            session=session,
            tenant_id=principal.tenant_id,
            catalog_id=catalog_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F17DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F17_ROUTER.patch("/{catalog_id}")
async def patch_partition_catalog(
    catalog_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = PartitionCatalogPatchRequest.model_validate(await request.json())
        result = await _F17_SERVICE.patch_catalog(
            session=session,
            tenant_id=principal.tenant_id,
            catalog_id=catalog_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid partition catalog patch payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F17DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F17_ROUTER.post("/{catalog_id}/backup")
async def create_backup_manifest(
    catalog_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F17_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for Storage Backup Manifest.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    try:
        req = BackupManifestRequest.model_validate(await request.json())
        result = await _F17_SERVICE.create_backup_manifest(
            session=session,
            tenant_id=principal.tenant_id,
            catalog_id=catalog_id,
            req=req,
        )
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid backup manifest payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F17DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F17_ROUTER.get("/{catalog_id}/stream", response_model=None)
async def stream_partition_catalog(
    catalog_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        catalog = await _F17_SERVICE.get_catalog(
            session=session,
            tenant_id=principal.tenant_id,
            catalog_id=catalog_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F17DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = catalog["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {catalog['catalog_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F17_ROUTER.delete("/{catalog_id}")
async def delete_partition_catalog(
    catalog_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F17_SERVICE.delete_catalog_preserving_backups(
            session=session,
            tenant_id=principal.tenant_id,
            catalog_id=catalog_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F17DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.headers["Cache-Control"] = "no-store"
    return result
