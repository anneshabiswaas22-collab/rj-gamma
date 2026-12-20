"""Layer 3 fail-closed FastAPI v2 router for R30-F41 (Lossless .potx/.pptx Slide-Master Lock)."""

from __future__ import annotations

from typing import Any

from core.r30_batch9.r30_f41_slide_master_lock import (
    SCHEMA_VERSION,
    F41DomainError,
    SlideMasterCreateRequest,
    SlideMasterLockService,
    SlideMasterPatchRequest,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)
_F41_SERVICE = SlideMasterLockService()

PRIMARY_PREFIX = "/api/v2/rj_gamma/lossless-potx-pptx-slide-master-lock"
ALIAS_PREFIX = "/api/v2/rj_gamma/f41/slide-masters"

router = APIRouter(tags=["R30-F41 Slide-Master Lock"])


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


def _register_routes(prefix: str) -> None:
    @router.post(prefix, name=f"create_master_lock_{prefix}")
    async def create_master_lock(
        request: Request,
        response: Response,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        response.headers["Cache-Control"] = "no-store"
        try:
            principal = await authenticate_request_async(
                request, session=session, required_role="editor"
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
            req = SlideMasterCreateRequest.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            return _err(
                422,
                "R30_VALIDATION_ERROR",
                "Invalid slide-master lock payload.",
                {"error": str(exc)},
            )
        try:
            data, created = await _F41_SERVICE.create_master_lock(
                session,
                tenant_id=principal.tenant_id,
                actor_id=principal.actor_id,
                idempotency_key=idempotency_key.strip(),
                req=req,
            )
        except F41DomainError as exc:
            return _err(exc.status_code, exc.code, exc.message, exc.details)
        return JSONResponse(
            status_code=201 if created else 200,
            headers={"Cache-Control": "no-store"},
            content=data,
        )

    @router.get(f"{prefix}/events/stream", name=f"stream_master_events_{prefix}")
    async def stream_master_events(
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        response.headers["Cache-Control"] = "no-store"
        try:
            principal = await authenticate_request_async(
                request, session=session, required_role="viewer"
            )
        except RjGammaAuthError as exc:
            return _err(exc.status_code, exc.code, exc.message)
        return StreamingResponse(
            _F41_SERVICE.stream_events(session, tenant_id=principal.tenant_id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @router.get(prefix, name=f"list_master_locks_{prefix}")
    async def list_master_locks(
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        response.headers["Cache-Control"] = "no-store"
        try:
            principal = await authenticate_request_async(
                request, session=session, required_role="viewer"
            )
        except RjGammaAuthError as exc:
            return _err(exc.status_code, exc.code, exc.message)
        try:
            items = await _F41_SERVICE.list_master_locks(session, tenant_id=principal.tenant_id)
        except F41DomainError as exc:
            return _err(exc.status_code, exc.code, exc.message, exc.details)
        return JSONResponse(
            status_code=200,
            headers={"Cache-Control": "no-store"},
            content={
                "schema_version": SCHEMA_VERSION,
                "items": items,
                "total": len(items),
            },
        )

    @router.get(f"{prefix}/{{item_id}}", name=f"get_master_lock_{prefix}")
    async def get_master_lock(
        item_id: str,
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        response.headers["Cache-Control"] = "no-store"
        try:
            principal = await authenticate_request_async(
                request, session=session, required_role="viewer"
            )
        except RjGammaAuthError as exc:
            return _err(exc.status_code, exc.code, exc.message)
        try:
            data = await _F41_SERVICE.get_master_lock(
                session, tenant_id=principal.tenant_id, master_id=item_id
            )
        except F41DomainError as exc:
            return _err(exc.status_code, exc.code, exc.message, exc.details)
        return JSONResponse(
            status_code=200,
            headers={"Cache-Control": "no-store"},
            content=data,
        )

    @router.patch(f"{prefix}/{{item_id}}", name=f"patch_master_lock_{prefix}")
    async def patch_master_lock(
        item_id: str,
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        response.headers["Cache-Control"] = "no-store"
        try:
            principal = await authenticate_request_async(
                request, session=session, required_role="editor"
            )
        except RjGammaAuthError as exc:
            return _err(exc.status_code, exc.code, exc.message)
        try:
            req = SlideMasterPatchRequest.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            return _err(
                422,
                "R30_VALIDATION_ERROR",
                "Invalid slide-master patch payload.",
                {"error": str(exc)},
            )
        try:
            data = await _F41_SERVICE.patch_master_lock(
                session, tenant_id=principal.tenant_id, master_id=item_id, req=req
            )
        except F41DomainError as exc:
            return _err(exc.status_code, exc.code, exc.message, exc.details)
        return JSONResponse(
            status_code=200,
            headers={"Cache-Control": "no-store"},
            content=data,
        )

    @router.delete(f"{prefix}/{{item_id}}", name=f"delete_master_lock_{prefix}")
    async def delete_master_lock(
        item_id: str,
        request: Request,
        response: Response,
        session: AsyncSession = _SESSION_DEP,
    ) -> Any:
        response.headers["Cache-Control"] = "no-store"
        try:
            principal = await authenticate_request_async(
                request, session=session, required_role="editor"
            )
        except RjGammaAuthError as exc:
            return _err(exc.status_code, exc.code, exc.message)
        try:
            data = await _F41_SERVICE.delete_master_lock(
                session, tenant_id=principal.tenant_id, master_id=item_id
            )
        except F41DomainError as exc:
            return _err(exc.status_code, exc.code, exc.message, exc.details)
        return JSONResponse(
            status_code=200,
            headers={"Cache-Control": "no-store"},
            content=data,
        )


_register_routes(PRIMARY_PREFIX)
_register_routes(ALIAS_PREFIX)
