"""Layer 3 fail-closed FastAPI v2 router for R30-F01 (Brand-Locked Slide Theme & Master Kit)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncGenerator
from typing import Any

from core.r30_batch1.r30_f01_brand_locked import (
    EVENT_TYPE,
    SCHEMA_VERSION,
    BrandLockedCreateRequest,
    BrandLockedProductionService,
    BrandLockedUpdateRequest,
    F01DomainError,
)
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F01_ROUTER = APIRouter(
    prefix="/rj_gamma/brand-locked-slide-theme-master-kit",
    tags=["R30-F01 Brand-Locked Theme Kit"],
)
_F01_SERVICE = BrandLockedProductionService()


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"schema_version": SCHEMA_VERSION, "code": code, "message": message, "details": details or {}},
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F01_ROUTER.post("")
async def create_brand_locked_kit(
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_simulate_pool_degradation: str | None = Header(default=None, alias="X-Simulate-Pool-Degradation"),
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
        req = BrandLockedCreateRequest.model_validate(raw)
        force_degraded = (x_simulate_pool_degradation or "").strip().lower() in {"1", "true", "yes"}
        result, created = await _F01_SERVICE.create_or_replay(
            session=session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem,
            req=req,
            force_degraded=force_degraded,
        )
    except ValidationError as exc:
        code = "R30_SSRF_BLOCKED" if "R30_SSRF_BLOCKED" in str(exc) else "R30_VALIDATION_ERROR"
        return _err(
            422,
            code,
            "Request validation failed.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F01DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    response.status_code = 201 if created else 200
    response.headers["X-Idempotent-Replayed"] = "false" if created else "true"
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F01_ROUTER.get("")
async def list_brand_locked_kits(
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
    except RjGammaAuthError as exc:
        return exc.to_response()
    items = await _F01_SERVICE.list_kits(session=session, tenant_id=principal.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"schema_version": SCHEMA_VERSION, "tenant_id": principal.tenant_id, "items": items, "count": len(items)}


@API_V2_R30_F01_ROUTER.get("/{kit_id}")
async def get_brand_locked_kit(
    kit_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        result = await _F01_SERVICE.get_kit(session=session, tenant_id=principal.tenant_id, kit_id=kit_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F01DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F01_ROUTER.get("/{kit_id}/theme-export")
async def export_brand_locked_theme(
    kit_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        kit = await _F01_SERVICE.get_kit(session=session, tenant_id=principal.tenant_id, kit_id=kit_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F01DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    spec = kit.get("spec") if isinstance(kit.get("spec"), dict) else {}
    palette = spec.get("palette") if isinstance(spec.get("palette"), list) else []

    role_colors: dict[str, str] = {}
    named_colors: dict[str, str] = {}
    for token in palette:
        if not isinstance(token, dict):
            continue
        hex_val = token.get("hex_value")
        if not isinstance(hex_val, str):
            continue
        role = token.get("role")
        name = token.get("name")
        if isinstance(role, str) and role not in role_colors:
            role_colors[role] = hex_val
        if isinstance(name, str) and name:
            named_colors[name] = hex_val

    first_color = next(iter(named_colors.values()), "#1E293B")
    second_color = list(named_colors.values())[1] if len(named_colors) > 1 else first_color
    primary = role_colors.get("primary", first_color)
    secondary = role_colors.get("secondary", second_color)
    heading_font = str(spec.get("heading_font") or "Inter, sans-serif")
    body_font = str(spec.get("body_font") or heading_font)

    css = (
        ":root {\n"
        f"  --rj-brand-primary: {primary};\n"
        f"  --rj-brand-secondary: {secondary};\n"
        f"  --rj-brand-font: {heading_font};\n"
        "}"
    )
    tokens: dict[str, Any] = {
        "brand_id": spec.get("brand_id"),
        "kit_name": spec.get("kit_name"),
        "wcag_level": spec.get("wcag_level", "AA"),
        "colors": {
            "primary": primary,
            "secondary": secondary,
            **named_colors,
        },
        "typography": {
            "heading_font": heading_font,
            "body_font": body_font,
        },
    }
    canonical_tokens = json.dumps(tokens, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(f"{css}\n{canonical_tokens}".encode()).hexdigest()

    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Artifact-SHA256"] = digest
    return {
        "kit_id": kit_id,
        "css_variables": css,
        "tokens": tokens,
        "sha256": digest,
        "schema_version": "1.0.0",
    }


@API_V2_R30_F01_ROUTER.patch("/{kit_id}/transition")
async def transition_brand_locked_kit(
    kit_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="editor")
        req = BrandLockedUpdateRequest.model_validate(await request.json())
        result = await _F01_SERVICE.transition_kit(
            session=session,
            tenant_id=principal.tenant_id,
            kit_id=kit_id,
            req=req,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except ValidationError as exc:
        return _err(
            422,
            "R30_VALIDATION_ERROR",
            "Invalid transition payload.",
            {"errors": exc.errors(include_url=False, include_context=False)},
        )
    except F01DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result


@API_V2_R30_F01_ROUTER.get("/{kit_id}/stream")
async def stream_brand_locked_kit(
    kit_id: str,
    request: Request,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="viewer")
        await _F01_SERVICE.get_kit(session=session, tenant_id=principal.tenant_id, kit_id=kit_id)
        events = await _F01_SERVICE.get_checkpoints(session=session, tenant_id=principal.tenant_id, kit_id=kit_id)
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F01DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)

    async def _gen() -> AsyncGenerator[str, None]:
        for evt in events:
            yield f"id: {evt['event_id']}\nevent: {EVENT_TYPE}\ndata: {json.dumps(evt, sort_keys=True)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@API_V2_R30_F01_ROUTER.delete("/{kit_id}")
async def delete_brand_locked_kit(
    kit_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = _SESSION_DEP,
) -> Any:
    try:
        principal = await authenticate_request_async(request, session, required_role="admin")
        result = await _F01_SERVICE.delete_kit_cascading(
            session=session,
            tenant_id=principal.tenant_id,
            kit_id=kit_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()
    except F01DomainError as exc:
        return _err(exc.http_status, exc.code, exc.message, exc.details)
    response.headers["Cache-Control"] = "no-store"
    return result
