"""FastAPI v2 router for R30-F79 (Open-Weight AI Model Research & Commercial-Safe Routing)."""

from __future__ import annotations

import uuid

from core.r30_batch16.r30_f79_open_weight_model_routing import (
    CreateOpenWeightRouteRequest,
    OpenWeightModelRoutingService,
    UpdateOpenWeightRouteRequest,
    sse_event_stream,
)
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

router = APIRouter(tags=["R30-F79 Open-Weight AI Model Research & Commercial-Safe Routing"])

PRIMARY_PREFIX = "/api/v2/r30-f79/open-weight-model-routing"
ALIAS_PREFIX = "/api/v2/open-weight-ai-model-research-commercial-safe-routing"
SESSION_DEP = Depends(get_async_session)


async def _auth(request: Request, session: AsyncSession, required_role: str):
    try:
        return await authenticate_request_async(request, session, required_role=required_role)  # type: ignore[arg-type]
    except RjGammaAuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
            headers={"Cache-Control": "no-store"},
        ) from exc


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


async def _create_handler(
    req: CreateOpenWeightRouteRequest,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "editor")
    key = (idempotency_key or "").strip() or f"idem-{uuid.uuid4().hex}"
    data, created = await OpenWeightModelRoutingService.create(
        session,
        tenant_id=principal.tenant_id,
        idempotency_key=key,
        req=req,
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return data


async def _list_handler(
    request: Request,
    response: Response,
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "viewer")
    items = await OpenWeightModelRoutingService.list_items(session, tenant_id=principal.tenant_id)
    return {"items": items, "count": len(items)}


async def _get_handler(
    item_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "viewer")
    return await OpenWeightModelRoutingService.get_item(
        session, tenant_id=principal.tenant_id, item_id=item_id
    )


async def _update_handler(
    item_id: str,
    req: UpdateOpenWeightRouteRequest,
    request: Request,
    response: Response,
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "editor")
    return await OpenWeightModelRoutingService.update_item(
        session, tenant_id=principal.tenant_id, item_id=item_id, req=req
    )


async def _delete_handler(
    item_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "editor")
    return await OpenWeightModelRoutingService.delete_item(
        session, tenant_id=principal.tenant_id, item_id=item_id
    )


async def _events_stream_handler(
    request: Request,
    session: AsyncSession = SESSION_DEP,
) -> StreamingResponse:
    principal = await _auth(request, session, "viewer")
    return StreamingResponse(
        sse_event_stream(principal.tenant_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


for _prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
    router.add_api_route(_prefix, _create_handler, methods=["POST"])
    router.add_api_route(_prefix, _list_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/events", _events_stream_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/events/stream", _events_stream_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _get_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _update_handler, methods=["PATCH"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _delete_handler, methods=["DELETE"])
