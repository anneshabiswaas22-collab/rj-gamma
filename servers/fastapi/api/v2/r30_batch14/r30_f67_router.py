"""FastAPI v2 router for R30-F67 (Live Presenter Mode, Polls & Phone Remote)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator

from core.r30_batch14.r30_f67_live_presenter_polls import (
    CastVoteRequest,
    CreateAudiencePollRequest,
    CreatePresenterSessionRequest,
    LivePresenterPollsService,
    UpdatePresenterSessionRequest,
    build_cloudevent,
)
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

router = APIRouter(tags=["R30-F67 Live Presenter Mode, Polls & Phone Remote"])

PRIMARY_PREFIX = "/api/v2/r30-f67/presenter-sessions"
ALIAS_PREFIX = "/api/v2/r30/live-presenter-mode-polls-phone-remote"
SESSION_DEP = Depends(get_async_session)


async def _auth(request: Request, session: AsyncSession, required_role: str):
    try:
        return await authenticate_request_async(
            request, session, required_role=required_role
        )  # type: ignore[arg-type]
    except RjGammaAuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
            headers={"Cache-Control": "no-store"},
        ) from exc


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


async def _create_handler(
    req: CreatePresenterSessionRequest,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "editor")
    key = (idempotency_key or "").strip() or f"idem-{uuid.uuid4().hex}"
    data, created = await LivePresenterPollsService.create(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.actor_id,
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
    items = await LivePresenterPollsService.list_items(
        session, tenant_id=principal.tenant_id
    )
    return {"items": items, "count": len(items)}


async def _get_handler(
    item_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "viewer")
    return await LivePresenterPollsService.get_item(
        session, tenant_id=principal.tenant_id, item_id=item_id
    )


async def _update_handler(
    item_id: str,
    req: UpdatePresenterSessionRequest,
    request: Request,
    response: Response,
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "editor")
    return await LivePresenterPollsService.update_item(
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
    return await LivePresenterPollsService.delete_item(
        session, tenant_id=principal.tenant_id, item_id=item_id
    )


async def _create_poll_handler(
    item_id: str,
    req: CreateAudiencePollRequest,
    request: Request,
    response: Response,
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "editor")
    response.status_code = status.HTTP_201_CREATED
    return await LivePresenterPollsService.create_poll(
        session, tenant_id=principal.tenant_id, session_id=item_id, req=req
    )


async def _cast_vote_handler(
    item_id: str,
    poll_id: str,
    req: CastVoteRequest,
    request: Request,
    response: Response,
    session: AsyncSession = SESSION_DEP,
) -> dict:
    _no_store(response)
    principal = await _auth(request, session, "viewer")
    return await LivePresenterPollsService.cast_vote(
        session,
        tenant_id=principal.tenant_id,
        session_id=item_id,
        poll_id=poll_id,
        req=req,
    )


async def _events_stream_handler(
    request: Request,
    session: AsyncSession = SESSION_DEP,
) -> StreamingResponse:
    principal = await _auth(request, session, "viewer")
    event = build_cloudevent(
        subject=principal.tenant_id,
        data={"status": "ready", "feature": "R30-F67"},
    )

    async def _gen() -> AsyncIterator[str]:
        yield f"event: live_presenter_mode_polls_phone_remote\ndata: {json.dumps(event)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


for _prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
    router.add_api_route(_prefix, _create_handler, methods=["POST"])
    router.add_api_route(_prefix, _list_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/events", _events_stream_handler, methods=["GET"])
    router.add_api_route(
        f"{_prefix}/events/stream", _events_stream_handler, methods=["GET"]
    )
    router.add_api_route(f"{_prefix}/{{item_id}}", _get_handler, methods=["GET"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _update_handler, methods=["PATCH"])
    router.add_api_route(f"{_prefix}/{{item_id}}", _delete_handler, methods=["DELETE"])
    router.add_api_route(
        f"{_prefix}/{{item_id}}/polls", _create_poll_handler, methods=["POST"]
    )
    router.add_api_route(
        f"{_prefix}/{{item_id}}/polls/{{poll_id}}/vote",
        _cast_vote_handler,
        methods=["POST"],
    )
