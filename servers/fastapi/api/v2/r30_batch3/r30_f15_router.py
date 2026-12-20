"""Layer 3 fail-closed FastAPI v2 router for R30-F15 (Automated Contract, Load & Regression CI Suite)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch3.r30_f15_ci_suite import (
    EVENT_TYPE,
    F15_RATE_LIMITER,
    SCHEMA_VERSION,
    AutomatedCiSuiteService,
    CiSnapshotPatchRequest,
    CiSnapshotRequest,
    F15DomainError,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F15_ROUTER = APIRouter(
    prefix="/rj_gamma/automated-contract-load-regression-ci-suite",
    tags=["R30-F15 Automated Contract, Load & Regression CI Suite"],
)
_F15_SERVICE = AutomatedCiSuiteService()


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
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
        headers=headers,
    )


@API_V2_R30_F15_ROUTER.post("")
async def create_ci_snapshot(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_ci_degradation: str | None = Header(default=None, alias="X-Simulate-CI-Degradation"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F15_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for CI Quality Suite.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = CiSnapshotRequest.model_validate(await request.json())
        force_degraded = (x_simulate_ci_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F15_SERVICE.evaluate_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
            force_degraded=force_degraded,
        )
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid CI quality snapshot payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F15DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F15_ROUTER.get("")
async def list_ci_snapshots(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    items = await _F15_SERVICE.list_snapshots(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F15_ROUTER.get("/{snapshot_id}")
async def get_ci_snapshot(
    snapshot_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F15_SERVICE.get_snapshot(session=session, tenant_id=principal.tenant_id, snapshot_id=snapshot_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F15DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F15_ROUTER.patch("/{snapshot_id}")
async def patch_ci_snapshot(
    snapshot_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = CiSnapshotPatchRequest.model_validate(await request.json())
        result = await _F15_SERVICE.patch_snapshot(session=session, tenant_id=principal.tenant_id, snapshot_id=snapshot_id, req=req)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid CI snapshot patch payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F15DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F15_ROUTER.get("/{snapshot_id}/stream", response_model=None)
async def stream_ci_snapshot(snapshot_id: str, request: Request, session: AsyncSession = _SESSION_DEP) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        snap = await _F15_SERVICE.get_snapshot(session=session, tenant_id=principal.tenant_id, snapshot_id=snapshot_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F15DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = snap["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {snap['snapshot_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@API_V2_R30_F15_ROUTER.delete("/{snapshot_id}")
async def delete_ci_snapshot(
    snapshot_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F15_SERVICE.delete_snapshot_preserving_findings(
            session=session, tenant_id=principal.tenant_id, snapshot_id=snapshot_id
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F15DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
