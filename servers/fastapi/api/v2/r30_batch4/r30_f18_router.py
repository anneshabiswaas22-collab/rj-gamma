"""Layer 3 fail-closed FastAPI v2 router for R30-F18 (R08 Zero-Knowledge E2EE Sensitive Vault Mode)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch4.r30_f18_e2ee_vault import (
    EVENT_TYPE,
    F18_RATE_LIMITER,
    SCHEMA_VERSION,
    F18DomainError,
    VaultDecryptRequest,
    VaultPatchRequest,
    VaultSealRequest,
    ZeroKnowledgeVaultService,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F18_ROUTER = APIRouter(
    prefix="/rj_gamma/r08-zero-knowledge-e2ee-sensitive-vault-mode",
    tags=["R30-F18 R08 Zero-Knowledge E2EE Sensitive Vault Mode"],
)
_F18_SERVICE = ZeroKnowledgeVaultService()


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


@API_V2_R30_F18_ROUTER.post("")
async def create_vault(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_vault_degradation: str | None = Header(default=None, alias="X-Simulate-Vault-Degradation"),
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
    except RjGammaAuthError as exc:
        return exc.to_response()

    decision = F18_RATE_LIMITER.check_and_consume(principal.tenant_id)
    if not decision.allowed:
        return _err(
            429,
            "R30_RATE_LIMIT_EXCEEDED",
            "Tenant rate limit exceeded for E2EE Vault.",
            {"retry_after_seconds": decision.retry_after_seconds},
            extra_headers={"Retry-After": str(decision.retry_after_seconds)},
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        return _err(400, "R30_MISSING_IDEMPOTENCY_KEY", "Idempotency-Key header is required.")

    try:
        req = VaultSealRequest.model_validate(await request.json())
        force_degraded = (x_simulate_vault_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F18_SERVICE.seal_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            idempotency_key=idem,
            req=req,
            force_degraded=force_degraded,
        )
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid vault seal payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F18DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F18_ROUTER.get("")
async def list_vaults(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    items = await _F18_SERVICE.list_vaults(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "items": items, "count": len(items)}


@API_V2_R30_F18_ROUTER.get("/{vault_id}")
async def get_vault(
    vault_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F18_SERVICE.get_vault(session=session, tenant_id=principal.tenant_id, vault_id=vault_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F18DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F18_ROUTER.post("/{vault_id}/decrypt")
async def decrypt_vault(vault_id: str, request: Request, response: Response, session: AsyncSession = _SESSION_DEP) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        req = VaultDecryptRequest.model_validate(await request.json())
        result = await _F18_SERVICE.decrypt_vault(session=session, tenant_id=principal.tenant_id, vault_id=vault_id, req=req)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid decrypt payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F18DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F18_ROUTER.patch("/{vault_id}")
async def patch_vault(
    vault_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = VaultPatchRequest.model_validate(await request.json())
        result = await _F18_SERVICE.patch_vault(session=session, tenant_id=principal.tenant_id, vault_id=vault_id, req=req)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(422, "R30_VALIDATION_ERROR", "Invalid vault patch payload.", {"errors": exc.errors(include_url=False, include_context=False)})
    except F18DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F18_ROUTER.get("/{vault_id}/stream", response_model=None)
async def stream_vault(vault_id: str, request: Request, session: AsyncSession = _SESSION_DEP) -> StreamingResponse | JSONResponse:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        vault = await _F18_SERVICE.get_vault(session=session, tenant_id=principal.tenant_id, vault_id=vault_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F18DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    evt = vault["cloudevent"]

    async def _gen() -> AsyncGenerator[str, None]:
        yield f"id: {vault['vault_id']}-1\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@API_V2_R30_F18_ROUTER.delete("/{vault_id}")
async def delete_vault(
    vault_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F18_SERVICE.delete_vault_preserving_audit(session=session, tenant_id=principal.tenant_id, vault_id=vault_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F18DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
