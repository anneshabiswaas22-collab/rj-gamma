"""Layer 3 fail-closed FastAPI v2 router for R30-F36 (Active-Active Multi-Region Geo-Replication)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch8.r30_f36_geo_replication import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    F36DomainError,
    GeoReplicationProductionService,
    ShardCreateRequest,
    ShardFailoverRequest,
    ShardPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F36_SERVICE = GeoReplicationProductionService()

API_V2_R30_F36_ROUTER = APIRouter(
    prefix="/rj_gamma/active-active-multi-region-geo-replication",
    tags=["R30-F36 Geo Replication"],
)


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
    )


@API_V2_R30_F36_ROUTER.post("")
async def create_shard(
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
        req = ShardCreateRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid geo-replication shard payload.", {"error": str(exc)})
    try:
        data, created = await _F36_SERVICE.create_shard(
            session, tenant_id=principal.tenant_id, idempotency_key=idempotency_key.strip(), req=req
        )
    except F36DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=201 if created else 200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F36_ROUTER.get("")
async def list_shards(request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    items = await _F36_SERVICE.list_shards(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"schema_version": SCHEMA_VERSION, "items": items, "total": len(items)},
    )


@API_V2_R30_F36_ROUTER.get("/{shard_id}")
async def get_shard(
    shard_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F36_SERVICE.get_shard(session, tenant_id=principal.tenant_id, shard_id=shard_id)
    except F36DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F36_ROUTER.patch("/{shard_id}")
async def patch_shard(
    shard_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        req = ShardPatchRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid geo-replication patch payload.", {"error": str(exc)})
    try:
        data = await _F36_SERVICE.patch_shard(session, tenant_id=principal.tenant_id, shard_id=shard_id, req=req)
    except F36DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F36_ROUTER.post("/{shard_id}/failover")
async def failover_shard(
    shard_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body) if raw_body.strip() else {}
        req = ShardFailoverRequest.model_validate(payload)
    except (ValidationError, ValueError) as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid failover payload.", {"error": str(exc)})
    try:
        data = await _F36_SERVICE.promote_failover(session, tenant_id=principal.tenant_id, shard_id=shard_id, req=req)
    except F36DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)


@API_V2_R30_F36_ROUTER.get("/{shard_id}/stream")
async def stream_shard(shard_id: str, request: Request, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(request, session=session, required_role="viewer")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F36_SERVICE.get_shard(session, tenant_id=principal.tenant_id, shard_id=shard_id)
    except F36DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"event: {EVENT_TYPE}\ndata: {json.dumps(data['cloudevent'])}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@API_V2_R30_F36_ROUTER.delete("/{shard_id}")
async def delete_shard(
    shard_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = await authenticate_request_async(request, session=session, required_role="editor")
    except RjGammaAuthError as exc:
        return _err(exc.status_code, exc.code, exc.message)
    try:
        data = await _F36_SERVICE.delete_shard(session, tenant_id=principal.tenant_id, shard_id=shard_id)
    except F36DomainError as exc:
        return _err(exc.status_code, exc.code, exc.message, exc.details)
    return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content=data)
