"""Layer 3 fail-closed FastAPI v2 router for R30-F09 (R22 Authzed ReBAC & Tenant Isolation)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch2.r30_f09_rebac import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    F09DomainError,
    RebacCheckRequest,
    RebacIsolationProductionService,
    RebacPolicyCreateRequest,
    RebacPolicyUpdateRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F09_ROUTER = APIRouter(
    prefix="/rj_gamma/r22-authzed-rebac-tenant-isolation",
    tags=["R30-F09 Authzed ReBAC & Tenant Isolation"],
)
_F09_SERVICE = RebacIsolationProductionService()


def _err(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "schema_version": SCHEMA_VERSION,
            "code": code,
            "message": message,
            "details": details or {},
        },
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F09_ROUTER.post("")
async def create_rebac_policy(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_pool_degradation: str | None = Header(
        default=None, alias="X-Simulate-Pool-Degradation"
    ),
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
        raw = await request.json()
        req = RebacPolicyCreateRequest.model_validate(raw)
        force_degraded = (x_simulate_pool_degradation or "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        result, created = await _F09_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
            force_degraded=force_degraded,
        )
    except json.JSONDecodeError:
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Request validation failed.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F09DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F09_ROUTER.get("")
async def list_rebac_policies(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        items = await _F09_SERVICE.list_policies(session=session, tenant_id=principal.tenant_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F09DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return {
        "schema_version": SCHEMA_VERSION,
        "tenant_id": principal.tenant_id,
        "items": items,
        "count": len(items),
    }


@API_V2_R30_F09_ROUTER.get("/{policy_id}")
async def get_rebac_policy(
    policy_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F09_SERVICE.get_policy(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F09DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F09_ROUTER.patch("/{policy_id}")
async def update_rebac_policy(
    policy_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        raw = await request.json()
        req = RebacPolicyUpdateRequest.model_validate(raw)
        result = await _F09_SERVICE.update_policy(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except json.JSONDecodeError:
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid policy update payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F09DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F09_ROUTER.post("/{policy_id}/check")
async def check_rebac_permission(
    policy_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        raw = await request.json()
        req = RebacCheckRequest.model_validate(raw)
        result = await _F09_SERVICE.evaluate_permission(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except json.JSONDecodeError:
        return _err(400, "R30_INVALID_JSON", "Request body must be valid JSON.")
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid permission check payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F09DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F09_ROUTER.get("/{policy_id}/stream", response_model=None)
async def stream_rebac_outbox(
    policy_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        events = await _F09_SERVICE.get_outbox_events(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F09DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        for evt in events:
            yield (
                f"id: {evt['id']}\n"
                f"event: {EVENT_TYPE}\n"
                f"data: {json.dumps(evt, sort_keys=True)}\n\n"
            )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F09_ROUTER.delete("/{policy_id}")
async def delete_rebac_policy(
    policy_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F09_SERVICE.delete_policy_cascading(
            session=session,
            tenant_id=principal.tenant_id,
            policy_id=policy_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F09DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
