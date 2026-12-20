"""FastAPI v2 router for R30-F04 (R17 Custom Illustration & Diagram Gen)."""

from __future__ import annotations

import hashlib
import html
from collections.abc import AsyncIterator
from typing import Any

from core.r30_batch1.r30_f04_diagram_gen import (
    DiagramCreateRequest,
    DiagramUpdateRequest,
    F04DomainError,
    create_diagram,
    delete_diagram,
    format_diagram_sse_frames,
    get_diagram,
    get_tenant_usage,
    list_diagrams,
    update_diagram,
)
from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession

from api.v2.rj_gamma_auth import RjGammaAuthError, authenticate_request_async

_SESSION_DEP = Depends(get_async_session)

API_V2_R30_F04_ROUTER = APIRouter(
    prefix="/rj_gamma/r17-custom-illustration-diagram-gen",
    tags=["R30-F04 Diagram Gen"],
)


def _domain_error_response(exc: F04DomainError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": exc.code,
            "message": exc.message,
            "http_status": exc.status_code,
        },
        headers={"Cache-Control": "no-store"},
    )


def _render_fixed_canvas_svg(
    *,
    diagram_type: str,
    prompt: str,
    brand_colors: list[str],
    diagram_ast: dict[str, Any],
) -> str:
    primary = html.escape(brand_colors[0] if len(brand_colors) >= 1 else "#1D4ED8", quote=True)
    ink = html.escape(brand_colors[1] if len(brand_colors) >= 2 else "#0F172A", quote=True)
    surface = html.escape(brand_colors[2] if len(brand_colors) >= 3 else "#F8FAFC", quote=True)
    safe_type = html.escape(diagram_type, quote=True)
    safe_title = html.escape(prompt[:80], quote=True)

    nodes = diagram_ast.get("nodes") if isinstance(diagram_ast.get("nodes"), list) else []
    edges = diagram_ast.get("edges") if isinstance(diagram_ast.get("edges"), list) else []

    elements: list[str] = [
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="450" viewBox="0 0 800 450" '
            f'role="img" aria-label="{safe_type} diagram">'
        ),
        f'<rect x="0" y="0" width="800" height="450" rx="12" fill="{surface}" />',
        (
            f'<text x="400" y="48" text-anchor="middle" font-family="sans-serif" '
            f'font-size="18" font-weight="600" fill="{ink}">{safe_title}</text>'
        ),
    ]

    node_positions: dict[str, tuple[int, int]] = {}
    visible_nodes = nodes[:6]
    if visible_nodes:
        count = len(visible_nodes)
        box_w = min(130, max(88, (720 - (count - 1) * 20) // count))
        box_h = 84
        total_w = count * box_w + (count - 1) * 20
        start_x = (800 - total_w) // 2
        y = 190
        for idx, node in enumerate(visible_nodes):
            if not isinstance(node, dict):
                continue
            node_id = str(node.get("id") or f"n{idx + 1}")
            label = html.escape(str(node.get("label") or node_id)[:24], quote=True)
            x = start_x + idx * (box_w + 20)
            node_positions[node_id] = (x, y)
            if diagram_type == "illustration":
                cx = x + box_w // 2
                cy = y + box_h // 2
                r = min(box_w, box_h) // 2
                elements.append(
                    f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{primary}" opacity="0.16" '
                    f'stroke="{primary}" stroke-width="2" />'
                )
                elements.append(
                    f'<text x="{cx}" y="{cy + 4}" text-anchor="middle" '
                    f'font-family="sans-serif" font-size="12" fill="{ink}">{label}</text>'
                )
            else:
                elements.append(
                    f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="8" '
                    f'fill="#FFFFFF" stroke="{primary}" stroke-width="2" />'
                )
                elements.append(
                    f'<text x="{x + box_w // 2}" y="{y + box_h // 2 + 4}" text-anchor="middle" '
                    f'font-family="sans-serif" font-size="12" fill="{ink}">{label}</text>'
                )

        for edge in edges:
            if not isinstance(edge, dict):
                continue
            src = node_positions.get(str(edge.get("source") or ""))
            dst = node_positions.get(str(edge.get("target") or ""))
            if src and dst:
                elements.append(
                    f'<line x1="{src[0] + box_w}" y1="{src[1] + box_h // 2}" '
                    f'x2="{dst[0]}" y2="{dst[1] + box_h // 2}" '
                    f'stroke="{primary}" stroke-width="2" />'
                )

    elements.append("</svg>")
    return "".join(elements)


@API_V2_R30_F04_ROUTER.post("")
async def create_diagram_endpoint(
    payload: DiagramCreateRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    """Create a custom illustration or diagram (editor role, Idempotency-Key required)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="editor",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    cleaned_key = (idempotency_key or "").strip()
    if not cleaned_key:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "code": "MISSING_IDEMPOTENCY_KEY",
                "message": "Idempotency-Key header is required.",
                "http_status": status.HTTP_400_BAD_REQUEST,
            },
            headers={"Cache-Control": "no-store"},
        )

    try:
        diagram, created = await create_diagram(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=cleaned_key,
            req=payload,
        )
    except F04DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        content=diagram.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F04_ROUTER.get("")
async def list_diagrams_endpoint(
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    """List diagrams belonging strictly to the authenticated tenant (viewer role)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    items = await list_diagrams(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "tenant_id": principal.tenant_id,
            "count": len(items),
            "items": [item.model_dump(mode="json") for item in items],
        },
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F04_ROUTER.get("/usage")
async def get_usage_endpoint(
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    """Return immutable tenant usage ledger totals (viewer role)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    usage = await get_tenant_usage(session, tenant_id=principal.tenant_id)
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=usage.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F04_ROUTER.get("/{diagram_id}")
async def get_diagram_endpoint(
    diagram_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    """Retrieve a single diagram owned by the authenticated tenant (viewer role)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        diagram = await get_diagram(
            session,
            tenant_id=principal.tenant_id,
            diagram_id=diagram_id,
        )
    except F04DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=diagram.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F04_ROUTER.get("/{diagram_id}/svg", response_model=None)
async def get_diagram_svg_endpoint(
    diagram_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> Response | JSONResponse:
    """Render deterministic SVG markup for a tenant-owned diagram (viewer role)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        diagram = await get_diagram(
            session,
            tenant_id=principal.tenant_id,
            diagram_id=diagram_id,
        )
    except F04DomainError as exc:
        return _domain_error_response(exc)

    svg_xml = _render_fixed_canvas_svg(
        diagram_type=diagram.diagram_type,
        prompt=diagram.prompt,
        brand_colors=diagram.brand_colors,
        diagram_ast=diagram.diagram_ast,
    )
    digest = hashlib.sha256(svg_xml.encode("utf-8")).hexdigest()
    return Response(
        content=svg_xml,
        media_type="image/svg+xml",
        headers={
            "X-Artifact-SHA256": digest,
            "Cache-Control": "no-store",
        },
    )


@API_V2_R30_F04_ROUTER.patch("/{diagram_id}")
async def update_diagram_endpoint(
    diagram_id: str,
    payload: DiagramUpdateRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    """Update a diagram with optimistic locking (editor role, 409 on stale version)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="editor",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        diagram = await update_diagram(
            session,
            tenant_id=principal.tenant_id,
            diagram_id=diagram_id,
            req=payload,
        )
    except F04DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=diagram.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@API_V2_R30_F04_ROUTER.get("/{diagram_id}/stream", response_model=None)
async def stream_diagram_endpoint(
    diagram_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> StreamingResponse | JSONResponse:
    """Stream SSE events for a diagram (viewer role)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="viewer",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        diagram = await get_diagram(
            session,
            tenant_id=principal.tenant_id,
            diagram_id=diagram_id,
        )
    except F04DomainError as exc:
        return _domain_error_response(exc)

    frames = format_diagram_sse_frames(diagram)

    async def _event_stream() -> AsyncIterator[str]:
        for frame in frames:
            yield frame

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@API_V2_R30_F04_ROUTER.delete("/{diagram_id}")
async def delete_diagram_endpoint(
    diagram_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    session: AsyncSession = _SESSION_DEP,
) -> JSONResponse:
    """Delete a diagram permanently while preserving immutable usage ledger (admin role)."""
    try:
        principal = await authenticate_request_async(
            request,
            session,
            required_role="admin",
            requested_tenant_id=tenant_id,
        )
    except RjGammaAuthError as exc:
        return exc.to_response()

    try:
        result = await delete_diagram(
            session,
            tenant_id=principal.tenant_id,
            diagram_id=diagram_id,
        )
    except F04DomainError as exc:
        return _domain_error_response(exc)

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=result,
        headers={"Cache-Control": "no-store"},
    )
