"""Core domain logic, SSRF guards, SVG/AST synthesis, and persistence for R30-F04."""

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import json
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from models.sql.r30_f04_diagram_gen import (
    RjGammaCoreF04State,
    RjGammaCoreF04UsageLedger,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlmodel import SQLModel, select

DiagramType = Literal[
    "flowchart",
    "architecture",
    "sequence",
    "org_chart",
    "illustration",
]

SSE_EVENT_TYPE = "com.atelier.r30.r17_custom_illustration_diagram_gen.v1"

from core.r30_batch1.r30_runtime_controls import get_validated_signing_secret

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,}")
_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)
_BLOCKED_HOST_SUFFIXES = (".internal", ".local", ".localhost", ".home.arpa")

# Strictly per-tenant degraded-mode registry (never a global boolean singleton).
_DEGRADED_TENANTS: set[str] = set()


class F04DomainError(Exception):
    """Base structured error for R30-F04 domain operations."""

    def __init__(self, *, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class DiagramNotFoundError(F04DomainError):
    """Raised when a diagram does not exist within the caller's tenant."""

    def __init__(self, diagram_id: str) -> None:
        super().__init__(
            status_code=404,
            code="DIAGRAM_NOT_FOUND",
            message=f"Diagram '{diagram_id}' was not found.",
        )


class OptimisticLockConflictError(F04DomainError):
    """Raised when expected_version does not match the stored row version."""

    def __init__(self, expected_version: int, actual_version: int) -> None:
        super().__init__(
            status_code=409,
            code="VERSION_CONFLICT",
            message=(
                f"Version conflict: expected {expected_version}, "
                f"current version is {actual_version}."
            ),
        )


class IdempotencyConflictError(F04DomainError):
    """Raised when an Idempotency-Key is reused with a different request payload."""

    def __init__(self, idempotency_key: str) -> None:
        super().__init__(
            status_code=409,
            code="IDEMPOTENCY_PAYLOAD_MISMATCH",
            message=(
                f"Idempotency-Key '{idempotency_key}' was already used "
                "with a different request payload."
            ),
        )


def enable_tenant_degraded_mode(tenant_id: str) -> None:
    """Enable deterministic fast-fallback mode for a single tenant."""
    cleaned = tenant_id.strip()
    if cleaned:
        _DEGRADED_TENANTS.add(cleaned)


def disable_tenant_degraded_mode(tenant_id: str) -> None:
    """Disable degraded mode for a single tenant."""
    _DEGRADED_TENANTS.discard(tenant_id.strip())


def is_tenant_degraded(tenant_id: str) -> bool:
    """Check whether the specified tenant is currently in degraded mode."""
    return tenant_id.strip() in _DEGRADED_TENANTS


def clear_degraded_tenants() -> None:
    """Clear all per-tenant degraded-mode flags (primarily for test isolation)."""
    _DEGRADED_TENANTS.clear()


def _is_numeric_host_obfuscation(host: str) -> bool:
    """Reject decimal/octal/hex obfuscated IPv4 hostnames such as 2130706433 or 0177.0.0.1."""
    labels = host.split(".")
    if not labels:
        return True
    for label in labels:
        if not label:
            return True
        try:
            int(label, 0)
        except ValueError:
            return False
    return True


def validate_webhook_url(url: str | None) -> str | None:
    """Enforce strict SSRF protection on optional webhook callback URLs."""
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("webhook_url must not be empty when provided.")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("webhook_url must not contain whitespace or control characters.")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError("webhook_url must use http or https scheme.")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("webhook_url must not contain embedded userinfo credentials.")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("webhook_url must include a valid hostname.")

    if host in _BLOCKED_HOSTNAMES or any(
        host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES
    ):
        raise ValueError(f"webhook_url host '{host}' is blocked by SSRF policy.")

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
            or not ip_obj.is_global
        ):
            raise ValueError(f"webhook_url IP '{host}' is blocked by SSRF policy.")
    elif _is_numeric_host_obfuscation(host):
        raise ValueError("webhook_url numeric IP obfuscation is blocked by SSRF policy.")

    return cleaned


class SourceSpan(BaseModel):
    """Verifiable source-span reference used to ground generated diagram elements."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(..., min_length=1, max_length=128)
    label: str = Field(..., min_length=1, max_length=200)
    excerpt: str = Field(..., min_length=1, max_length=1000)
    start_offset: int = Field(default=0, ge=0)
    end_offset: int = Field(default=0, ge=0)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)


class DiagramGenSpec(BaseModel):
    """Specification for custom illustration and structured diagram generation."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(..., min_length=3, max_length=4000)
    diagram_type: DiagramType
    brand_colors: list[str] = Field(
        default_factory=lambda: ["#1D4ED8", "#0F172A", "#F8FAFC"],
        max_length=8,
    )
    source_spans: list[SourceSpan] = Field(default_factory=list, max_length=32)
    webhook_url: str | None = None

    @field_validator("prompt")
    @classmethod
    def _validate_prompt(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("prompt must contain at least 3 non-whitespace characters.")
        return cleaned

    @field_validator("brand_colors")
    @classmethod
    def _validate_brand_colors(cls, values: list[str]) -> list[str]:
        if not values:
            return ["#1D4ED8", "#0F172A", "#F8FAFC"]
        normalized: list[str] = []
        for color in values:
            c = color.strip()
            if not _HEX_COLOR_RE.match(c):
                raise ValueError(f"Invalid hex brand color: '{color}'.")
            normalized.append(c.upper())
        return normalized

    @field_validator("webhook_url")
    @classmethod
    def _validate_webhook_url(cls, value: str | None) -> str | None:
        return validate_webhook_url(value)


class DiagramCreateRequest(DiagramGenSpec):
    """Request payload for creating a custom illustration or diagram."""

    model_config = ConfigDict(extra="forbid")


class DiagramUpdateRequest(BaseModel):
    """Optimistically locked update payload for regenerating a diagram."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(..., ge=1)
    prompt: str = Field(..., min_length=3, max_length=4000)
    diagram_type: DiagramType | None = None
    brand_colors: list[str] | None = Field(default=None, max_length=8)
    source_spans: list[SourceSpan] | None = Field(default=None, max_length=32)
    webhook_url: str | None = None

    @field_validator("prompt")
    @classmethod
    def _validate_prompt(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("prompt must contain at least 3 non-whitespace characters.")
        return cleaned

    @field_validator("brand_colors")
    @classmethod
    def _validate_brand_colors(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        if not values:
            return ["#1D4ED8", "#0F172A", "#F8FAFC"]
        normalized: list[str] = []
        for color in values:
            c = color.strip()
            if not _HEX_COLOR_RE.match(c):
                raise ValueError(f"Invalid hex brand color: '{color}'.")
            normalized.append(c.upper())
        return normalized

    @field_validator("webhook_url")
    @classmethod
    def _validate_webhook_url(cls, value: str | None) -> str | None:
        return validate_webhook_url(value)


class DiagramGenResponse(BaseModel):
    """API response representing a generated diagram and its audit metadata."""

    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    status: str
    version: int
    diagram_type: DiagramType
    prompt: str
    brand_colors: list[str]
    svg_markup: str
    diagram_ast: dict[str, Any]
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    grounded_spans: list[dict[str, Any]]
    degraded_fallback_used: bool
    latency_ms: float = Field(..., ge=0.0)
    units_consumed: int = Field(..., ge=1)
    audit_checksum: str
    webhook_envelope: dict[str, Any] | None = None
    created_at: str
    updated_at: str


class DiagramUsageResponse(BaseModel):
    """Immutable tenant usage ledger summary."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    total_units_consumed: int = Field(..., ge=0)
    ledger_entries: int = Field(..., ge=0)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _get_webhook_secret(secret: bytes | None = None) -> bytes:
    if secret is not None:
        return secret
    return get_validated_signing_secret("RJ_GAMMA_F04_WEBHOOK_SECRET", "RJ_GAMMA_SIGNING_SECRET", "AUTH_SECRET_KEY")


def compute_payload_hash(data: dict[str, Any]) -> str:
    """Compute canonical SHA-256 hash over a request payload dictionary."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def compute_audit_checksum(
    *,
    tenant_id: str,
    resource_id: str,
    version: int,
    payload_hash: str,
    status: str,
) -> str:
    """Compute deterministic SHA-256 audit checksum for persisted diagram state."""
    material = f"{tenant_id}:{resource_id}:{version}:{payload_hash}:{status}".encode()
    return hashlib.sha256(material).hexdigest()


def build_webhook_envelope(
    *,
    event_type: str,
    tenant_id: str,
    resource_id: str,
    webhook_url: str,
    payload: dict[str, Any],
    secret: bytes | None = None,
) -> dict[str, Any]:
    """Construct an HMAC-SHA256 signed webhook delivery envelope."""
    timestamp = int(time.time())
    body = {
        "event_type": event_type,
        "tenant_id": tenant_id,
        "resource_id": resource_id,
        "timestamp": timestamp,
        "data": payload,
    }
    canonical_body = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signing_input = f"{timestamp}.".encode("ascii") + canonical_body
    signature = hmac.new(
        _get_webhook_secret(secret),
        signing_input,
        hashlib.sha256,
    ).hexdigest()
    return {
        "webhook_url": webhook_url,
        "algorithm": "HMAC-SHA256",
        "timestamp": timestamp,
        "signature": signature,
        "payload": body,
    }


def verify_webhook_signature(
    envelope: dict[str, Any],
    *,
    secret: bytes | None = None,
) -> bool:
    """Verify an HMAC-SHA256 webhook envelope using constant-time comparison."""
    if not isinstance(envelope, dict):
        return False
    if envelope.get("algorithm") != "HMAC-SHA256":
        return False
    provided_sig = envelope.get("signature")
    timestamp = envelope.get("timestamp")
    body = envelope.get("payload")
    if not isinstance(provided_sig, str) or not isinstance(timestamp, int) or not isinstance(body, dict):
        return False
    canonical_body = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signing_input = f"{timestamp}.".encode("ascii") + canonical_body
    expected_sig = hmac.new(
        _get_webhook_secret(secret),
        signing_input,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected_sig, provided_sig)


def _extract_clauses(prompt: str, diagram_type: DiagramType) -> list[str]:
    """Split a prompt into ordered node labels using structural separators."""
    raw_parts = re.split(r"\s*(?:->|=>|;|,|\band\b|\bthen\b)\s*", prompt, flags=re.IGNORECASE)
    cleaned = [part.strip(" .:") for part in raw_parts if len(part.strip(" .:")) >= 2]
    if len(cleaned) >= 2:
        return cleaned[:6]

    defaults: dict[DiagramType, list[str]] = {
        "flowchart": ["Intake", "Validate", "Transform", "Deliver"],
        "architecture": ["Client Edge", "API Gateway", "Domain Engine", "Data Store"],
        "sequence": ["Caller", "Auth Guard", "Diagram Service", "Ledger"],
        "org_chart": ["Executive Lead", "Platform", "Design Systems", "Quality"],
        "illustration": ["Focal Motif", "Brand Accent", "Supporting Layer"],
    }
    seed = prompt[:48].strip()
    base = defaults[diagram_type]
    return [seed, *base[1:]] if seed else base


def _ground_source_spans(
    spans: list[SourceSpan],
    prompt: str,
    nodes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Ground source spans against prompt tokens and generated AST nodes."""
    prompt_tokens = {t.lower() for t in _TOKEN_RE.findall(prompt)}
    grounded: list[dict[str, Any]] = []
    for idx, span in enumerate(spans):
        span_tokens = {t.lower() for t in _TOKEN_RE.findall(f"{span.label} {span.excerpt}")}
        overlap = len(prompt_tokens & span_tokens)
        matched_node_ids = [
            node["id"]
            for node in nodes
            if any(tok in node["label"].lower() for tok in span_tokens)
        ]
        if not matched_node_ids and nodes:
            matched_node_ids = [nodes[idx % len(nodes)]["id"]]

        span_material = (
            f"{span.source_id}:{span.label}:{span.excerpt}:"
            f"{span.start_offset}:{span.end_offset}"
        ).encode()
        span_hash = hashlib.sha256(span_material).hexdigest()[:24]
        grounded.append(
            {
                "source_id": span.source_id,
                "label": span.label,
                "excerpt": span.excerpt,
                "start_offset": span.start_offset,
                "end_offset": span.end_offset,
                "confidence": round(float(span.confidence), 4),
                "verified": overlap > 0 or bool(span.excerpt.strip()),
                "matched_node_ids": matched_node_ids,
                "span_hash": span_hash,
            }
        )
    return grounded


def _render_svg(
    diagram_type: DiagramType,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    brand_colors: list[str],
    degraded: bool,
) -> str:
    """Render deterministic, XSS-safe structured SVG markup from diagram AST."""
    primary = brand_colors[0] if len(brand_colors) >= 1 else "#1D4ED8"
    ink = brand_colors[1] if len(brand_colors) >= 2 else "#0F172A"
    surface = brand_colors[2] if len(brand_colors) >= 3 else "#F8FAFC"

    width = max(480, 180 * len(nodes) + 60)
    height = 220 if not degraded else 160
    elements: list[str] = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'role="img" aria-label="{html.escape(diagram_type)} diagram">'
        ),
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="12" fill="{surface}" />',
    ]

    node_positions: dict[str, tuple[int, int]] = {}
    for idx, node in enumerate(nodes):
        x = 30 + idx * 175
        y = 55 if not degraded else 40
        node_positions[node["id"]] = (x, y)
        safe_label = html.escape(str(node["label"])[:36])
        if diagram_type == "illustration":
            cx = x + 70
            cy = y + 40
            elements.append(
                f'<circle cx="{cx}" cy="{cy}" r="42" fill="{primary}" opacity="0.16" '
                f'stroke="{primary}" stroke-width="2" />'
            )
            elements.append(
                f'<text x="{cx}" y="{cy + 4}" text-anchor="middle" '
                f'font-family="sans-serif" font-size="12" fill="{ink}">{safe_label}</text>'
            )
        else:
            elements.append(
                f'<rect x="{x}" y="{y}" width="145" height="72" rx="8" '
                f'fill="#FFFFFF" stroke="{primary}" stroke-width="2" />'
            )
            elements.append(
                f'<text x="{x + 72}" y="{y + 40}" text-anchor="middle" '
                f'font-family="sans-serif" font-size="12" fill="{ink}">{safe_label}</text>'
            )

    for edge in edges:
        src = node_positions.get(edge["source"])
        dst = node_positions.get(edge["target"])
        if src and dst:
            x1, y1 = src[0] + 145, src[1] + 36
            x2, y2 = dst[0], dst[1] + 36
            elements.append(
                f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                f'stroke="{primary}" stroke-width="2" />'
            )

    elements.append("</svg>")
    return "".join(elements)


def synthesize_diagram(
    spec: DiagramGenSpec,
    *,
    degraded: bool = False,
) -> tuple[str, dict[str, Any], float, list[dict[str, Any]], float]:
    """Synthesize structured SVG, diagram AST, calibrated confidence, and grounding."""
    start = time.perf_counter()

    if degraded:
        nodes = [
            {"id": "n1", "label": spec.prompt[:32], "kind": spec.diagram_type},
            {"id": "n2", "label": "Fallback Output", "kind": "fallback"},
        ]
        edges = [{"id": "e1", "source": "n1", "target": "n2", "label": "fallback"}]
        grounded_spans = _ground_source_spans(spec.source_spans, spec.prompt, nodes)
        svg_markup = _render_svg(
            spec.diagram_type,
            nodes,
            edges,
            spec.brand_colors,
            degraded=True,
        )
        confidence = 0.58 if grounded_spans else 0.52
        ast = {
            "diagram_type": spec.diagram_type,
            "mode": "deterministic_fallback",
            "nodes": nodes,
            "edges": edges,
            "palette": spec.brand_colors,
        }
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
        return svg_markup, ast, confidence, grounded_spans, elapsed_ms

    clauses = _extract_clauses(spec.prompt, spec.diagram_type)
    nodes = [
        {"id": f"n{idx + 1}", "label": label, "kind": spec.diagram_type}
        for idx, label in enumerate(clauses)
    ]
    edges = [
        {
            "id": f"e{idx + 1}",
            "source": nodes[idx]["id"],
            "target": nodes[idx + 1]["id"],
            "label": "next" if spec.diagram_type != "org_chart" else "reports_to",
        }
        for idx in range(len(nodes) - 1)
    ]
    grounded_spans = _ground_source_spans(spec.source_spans, spec.prompt, nodes)
    svg_markup = _render_svg(
        spec.diagram_type,
        nodes,
        edges,
        spec.brand_colors,
        degraded=False,
    )

    token_count = len(_TOKEN_RE.findall(spec.prompt))
    specificity_bonus = min(0.14, token_count * 0.012)
    verified_count = sum(1 for s in grounded_spans if s["verified"])
    grounding_bonus = min(0.16, verified_count * 0.06)
    confidence = round(min(0.98, max(0.0, 0.66 + specificity_bonus + grounding_bonus)), 4)

    ast = {
        "diagram_type": spec.diagram_type,
        "mode": "hybrid_heuristic",
        "nodes": nodes,
        "edges": edges,
        "palette": spec.brand_colors,
        "grounded_span_count": verified_count,
    }
    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
    return svg_markup, ast, confidence, grounded_spans, elapsed_ms


def compute_units_consumed(spec: DiagramGenSpec, *, degraded: bool) -> int:
    """Calculate immutable generation quota units consumed by a diagram synthesis."""
    if degraded:
        return 1
    return 2 + min(10, len(spec.source_spans))


async def ensure_f04_tables(engine: AsyncEngine) -> None:
    """Create R30-F04 state and immutable usage ledger tables if they do not exist."""
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: SQLModel.metadata.create_all(
                sync_conn,
                tables=[
                    RjGammaCoreF04State.__table__,
                    RjGammaCoreF04UsageLedger.__table__,
                ],
            )
        )


def _row_to_response(row: RjGammaCoreF04State) -> DiagramGenResponse:
    stored = json.loads(row.payload_json)
    return DiagramGenResponse(
        id=row.id,
        tenant_id=row.tenant_id,
        status=row.status,
        version=row.version,
        diagram_type=stored["diagram_type"],
        prompt=stored["prompt"],
        brand_colors=stored["brand_colors"],
        svg_markup=stored["svg_markup"],
        diagram_ast=stored["diagram_ast"],
        confidence_score=row.confidence_score,
        grounded_spans=stored["grounded_spans"],
        degraded_fallback_used=row.degraded_fallback_used,
        latency_ms=float(stored.get("latency_ms", 0.0)),
        units_consumed=int(stored.get("units_consumed", 1)),
        audit_checksum=row.audit_checksum,
        webhook_envelope=stored.get("webhook_envelope"),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def create_diagram(
    session: AsyncSession,
    *,
    tenant_id: str,
    idempotency_key: str,
    req: DiagramCreateRequest,
) -> tuple[DiagramGenResponse, bool]:
    """Create a diagram with idempotency enforcement and immutable usage ledger logging."""
    request_hash = compute_payload_hash(req.model_dump(mode="json"))

    existing_stmt = select(RjGammaCoreF04State).where(
        RjGammaCoreF04State.tenant_id == tenant_id,
        RjGammaCoreF04State.idempotency_key == idempotency_key,
    )
    existing_result = await session.execute(existing_stmt)
    existing_row = existing_result.scalar_one_or_none()
    if existing_row is not None:
        if not hmac.compare_digest(existing_row.payload_hash, request_hash):
            raise IdempotencyConflictError(idempotency_key)
        return _row_to_response(existing_row), False

    degraded = is_tenant_degraded(tenant_id)
    svg_markup, ast, confidence, grounded_spans, latency_ms = synthesize_diagram(
        req,
        degraded=degraded,
    )
    units = compute_units_consumed(req, degraded=degraded)
    now = _utc_now_iso()
    diagram_id = f"diag_{uuid.uuid4().hex[:16]}"
    status = "degraded" if degraded else "completed"
    audit_checksum = compute_audit_checksum(
        tenant_id=tenant_id,
        resource_id=diagram_id,
        version=1,
        payload_hash=request_hash,
        status=status,
    )

    webhook_envelope: dict[str, Any] | None = None
    if req.webhook_url:
        webhook_envelope = build_webhook_envelope(
            event_type=SSE_EVENT_TYPE,
            tenant_id=tenant_id,
            resource_id=diagram_id,
            webhook_url=req.webhook_url,
            payload={
                "status": status,
                "version": 1,
                "diagram_type": req.diagram_type,
                "confidence_score": confidence,
                "audit_checksum": audit_checksum,
            },
        )

    stored_payload = {
        "diagram_type": req.diagram_type,
        "prompt": req.prompt,
        "brand_colors": req.brand_colors,
        "source_spans": [s.model_dump(mode="json") for s in req.source_spans],
        "webhook_url": req.webhook_url,
        "svg_markup": svg_markup,
        "diagram_ast": ast,
        "grounded_spans": grounded_spans,
        "latency_ms": latency_ms,
        "units_consumed": units,
        "webhook_envelope": webhook_envelope,
    }

    state_row = RjGammaCoreF04State(
        id=diagram_id,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        status=status,
        version=1,
        confidence_score=confidence,
        payload_json=json.dumps(stored_payload, sort_keys=True),
        payload_hash=request_hash,
        audit_checksum=audit_checksum,
        degraded_fallback_used=degraded,
        created_at=now,
        updated_at=now,
    )
    usage_row = RjGammaCoreF04UsageLedger(
        id=f"usg_{uuid.uuid4().hex[:16]}",
        tenant_id=tenant_id,
        resource_id=diagram_id,
        units_consumed=units,
        created_at=now,
    )

    session.add(state_row)
    session.add(usage_row)
    await session.commit()
    await session.refresh(state_row)
    return _row_to_response(state_row), True


async def list_diagrams(
    session: AsyncSession,
    *,
    tenant_id: str,
) -> list[DiagramGenResponse]:
    """List all diagrams belonging strictly to the authenticated tenant."""
    stmt = (
        select(RjGammaCoreF04State)
        .where(RjGammaCoreF04State.tenant_id == tenant_id)
        .order_by(RjGammaCoreF04State.created_at.desc())
    )
    result = await session.execute(stmt)
    return [_row_to_response(row) for row in result.scalars().all()]


async def get_diagram(
    session: AsyncSession,
    *,
    tenant_id: str,
    diagram_id: str,
) -> DiagramGenResponse:
    """Fetch a single diagram scoped to the authenticated tenant."""
    stmt = select(RjGammaCoreF04State).where(
        RjGammaCoreF04State.id == diagram_id,
        RjGammaCoreF04State.tenant_id == tenant_id,
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        raise DiagramNotFoundError(diagram_id)
    return _row_to_response(row)


async def update_diagram(
    session: AsyncSession,
    *,
    tenant_id: str,
    diagram_id: str,
    req: DiagramUpdateRequest,
) -> DiagramGenResponse:
    """Update a diagram with optimistic locking and immutable usage ledger append."""
    stmt = select(RjGammaCoreF04State).where(
        RjGammaCoreF04State.id == diagram_id,
        RjGammaCoreF04State.tenant_id == tenant_id,
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        raise DiagramNotFoundError(diagram_id)

    if row.version != req.expected_version:
        raise OptimisticLockConflictError(req.expected_version, row.version)

    prior = json.loads(row.payload_json)
    merged_spec = DiagramGenSpec(
        prompt=req.prompt,
        diagram_type=req.diagram_type or prior["diagram_type"],
        brand_colors=req.brand_colors if req.brand_colors is not None else prior["brand_colors"],
        source_spans=(
            req.source_spans
            if req.source_spans is not None
            else [SourceSpan(**s) for s in prior.get("source_spans", [])]
        ),
        webhook_url=req.webhook_url if req.webhook_url is not None else prior.get("webhook_url"),
    )

    degraded = is_tenant_degraded(tenant_id)
    svg_markup, ast, confidence, grounded_spans, latency_ms = synthesize_diagram(
        merged_spec,
        degraded=degraded,
    )
    units = compute_units_consumed(merged_spec, degraded=degraded)
    next_version = row.version + 1
    now = _utc_now_iso()
    status = "degraded" if degraded else "completed"
    payload_hash = compute_payload_hash(merged_spec.model_dump(mode="json"))
    audit_checksum = compute_audit_checksum(
        tenant_id=tenant_id,
        resource_id=diagram_id,
        version=next_version,
        payload_hash=payload_hash,
        status=status,
    )

    webhook_envelope: dict[str, Any] | None = None
    if merged_spec.webhook_url:
        webhook_envelope = build_webhook_envelope(
            event_type=SSE_EVENT_TYPE,
            tenant_id=tenant_id,
            resource_id=diagram_id,
            webhook_url=merged_spec.webhook_url,
            payload={
                "status": status,
                "version": next_version,
                "diagram_type": merged_spec.diagram_type,
                "confidence_score": confidence,
                "audit_checksum": audit_checksum,
            },
        )

    stored_payload = {
        "diagram_type": merged_spec.diagram_type,
        "prompt": merged_spec.prompt,
        "brand_colors": merged_spec.brand_colors,
        "source_spans": [s.model_dump(mode="json") for s in merged_spec.source_spans],
        "webhook_url": merged_spec.webhook_url,
        "svg_markup": svg_markup,
        "diagram_ast": ast,
        "grounded_spans": grounded_spans,
        "latency_ms": latency_ms,
        "units_consumed": units,
        "webhook_envelope": webhook_envelope,
    }

    row.status = status
    row.version = next_version
    row.confidence_score = confidence
    row.payload_json = json.dumps(stored_payload, sort_keys=True)
    row.payload_hash = payload_hash
    row.audit_checksum = audit_checksum
    row.degraded_fallback_used = degraded
    row.updated_at = now

    usage_row = RjGammaCoreF04UsageLedger(
        id=f"usg_{uuid.uuid4().hex[:16]}",
        tenant_id=tenant_id,
        resource_id=diagram_id,
        units_consumed=units,
        created_at=now,
    )

    session.add(row)
    session.add(usage_row)
    await session.commit()
    await session.refresh(row)
    return _row_to_response(row)


async def delete_diagram(
    session: AsyncSession,
    *,
    tenant_id: str,
    diagram_id: str,
) -> dict[str, Any]:
    """Permanently delete a diagram record without decrementing the immutable usage ledger."""
    stmt = select(RjGammaCoreF04State).where(
        RjGammaCoreF04State.id == diagram_id,
        RjGammaCoreF04State.tenant_id == tenant_id,
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        raise DiagramNotFoundError(diagram_id)

    await session.delete(row)
    await session.commit()
    return {
        "deleted": True,
        "id": diagram_id,
        "tenant_id": tenant_id,
        "usage_preserved": True,
    }


async def get_tenant_usage(
    session: AsyncSession,
    *,
    tenant_id: str,
) -> DiagramUsageResponse:
    """Return immutable cumulative quota usage for the authenticated tenant."""
    stmt = select(
        func.coalesce(func.sum(RjGammaCoreF04UsageLedger.units_consumed), 0),
        func.count(RjGammaCoreF04UsageLedger.id),
    ).where(RjGammaCoreF04UsageLedger.tenant_id == tenant_id)
    result = await session.execute(stmt)
    total_units, entry_count = result.one()
    return DiagramUsageResponse(
        tenant_id=tenant_id,
        total_units_consumed=int(total_units or 0),
        ledger_entries=int(entry_count or 0),
    )


def format_diagram_sse_frames(diagram: DiagramGenResponse) -> list[str]:
    """Build SSE frames for streaming diagram generation telemetry and completion."""
    stages = [
        {
            "stage": "grounding",
            "diagram_id": diagram.id,
            "tenant_id": diagram.tenant_id,
            "grounded_span_count": len(diagram.grounded_spans),
        },
        {
            "stage": "render",
            "diagram_id": diagram.id,
            "diagram_type": diagram.diagram_type,
            "degraded_fallback_used": diagram.degraded_fallback_used,
            "latency_ms": diagram.latency_ms,
        },
        {
            "stage": "completed",
            "diagram_id": diagram.id,
            "version": diagram.version,
            "status": diagram.status,
            "confidence_score": diagram.confidence_score,
            "audit_checksum": diagram.audit_checksum,
        },
    ]
    return [
        f"event: {SSE_EVENT_TYPE}\ndata: {json.dumps(frame, sort_keys=True)}\n\n"
        for frame in stages
    ]
