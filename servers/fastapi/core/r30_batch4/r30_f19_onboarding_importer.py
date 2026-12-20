"""Layer 2 production domain engine for R30-F19 (Zero-Friction Importer & Interactive Templates)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f19_onboarding_importer import (
    RjGammaImportedTemplateF19,
    RjGammaOnboardingProgressF19,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "internal.core.v1"
EVENT_TYPE = "com.atelier.r30.zero_friction_importer_interactive_templates.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/zero-friction-importer-interactive-templates"

LCP_HYDRATION_BUDGET_MS = 1200.0
STAGE_ORDER: tuple[str, ...] = (
    "UPLOAD",
    "ANALYZED",
    "TEMPLATE_MAPPED",
    "INTERACTIVE_READY",
)
NEXT_STAGE_MAP: dict[str, str] = {
    "UPLOAD": "ANALYZED",
    "ANALYZED": "TEMPLATE_MAPPED",
    "TEMPLATE_MAPPED": "INTERACTIVE_READY",
}

SourceFormat = Literal["markdown", "pptx_outline", "notion_blocks"]
OnboardingStage = Literal["UPLOAD", "ANALYZED", "TEMPLATE_MAPPED", "INTERACTIVE_READY"]
ProgressStatus = Literal["ACTIVE", "COMPLETED", "ARCHIVED"]

F19_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F19_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_SLIDE_HEADER_RE = re.compile(r"^(?:slide\s*\d+\s*[:\-]|#{1,3}\s+)", re.IGNORECASE)
_BULLET_RE = re.compile(r"^(?:[-*+]|\d+\.)\s+")
_INTERACTIVE_KEYWORDS = ("poll", "quiz", "calculator", "toggle", "filter", "metric", "chart", "interactive")


class F19DomainError(Exception):
    """Structured domain error for R30-F19 operations."""

    def __init__(
        self,
        code: str,
        message: str,
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class OnboardingImportCreateRequest(BaseModel):
    source_format: SourceFormat
    raw_content: str = Field(..., min_length=1, max_length=200_000)
    deck_title: str = Field(..., min_length=1, max_length=160)
    target_template_family: str = Field(default="executive-interactive", min_length=1, max_length=64)
    interactive_widgets_requested: int = Field(default=1, ge=0, le=50)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("raw_content", "deck_title", "target_template_family")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field cannot be blank")
        return cleaned


class OnboardingProgressPatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    status: ProgressStatus | None = None
    deck_title: str | None = Field(default=None, min_length=1, max_length=160)
    target_template_family: str | None = Field(default=None, min_length=1, max_length=64)
    notes: str | None = Field(default=None, max_length=500)


class OnboardingAdvanceRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    target_stage: OnboardingStage | None = None
    operator_note: str | None = Field(default=None, max_length=500)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _slugify(value: str) -> str:
    slug = _SLUG_RE.sub("-", value.lower()).strip("-")
    return slug[:96] or "imported-template"


def _compute_request_hash(req: OnboardingImportCreateRequest) -> str:
    canonical = json.dumps(
        req.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _compute_audit_checksum(
    *,
    progress_id: str,
    tenant_id: str,
    status: str,
    version: int,
    current_stage: str,
    source_format: str,
    payload_json: str,
) -> str:
    secret = get_validated_signing_secret()
    material = json.dumps(
        {
            "id": progress_id,
            "tenant_id": tenant_id,
            "status": status,
            "version": version,
            "current_stage": current_stage,
            "source_format": source_format,
            "payload_sha256": hashlib.sha256(payload_json.encode()).hexdigest(),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hmac.new(secret, material.encode(), hashlib.sha256).hexdigest()


def _verify_audit_checksum(row: RjGammaOnboardingProgressF19) -> bool:
    expected = _compute_audit_checksum(
        progress_id=row.id,
        tenant_id=row.tenant_id,
        status=row.status,
        version=row.version,
        current_stage=row.current_stage,
        source_format=row.source_format,
        payload_json=row.payload_json,
    )
    return hmac.compare_digest(expected, row.audit_checksum)


def _classify_layout(index: int, title: str, bullets: list[str], interactive_type: str | None) -> str:
    lowered = f"{title} {' '.join(bullets)}".lower()
    if index == 0:
        return "hero_cover"
    if interactive_type in {"poll", "quiz"}:
        return "interactive_poll"
    if any(token in lowered for token in ("kpi", "metric", "revenue", "growth", "%", "$")):
        return "metrics_grid"
    if any(token in lowered for token in ("compare", "vs", "matrix", "benchmark")):
        return "comparison_table"
    if any(token in lowered for token in ("roadmap", "timeline", "phase", "q1", "q2", "q3", "q4")):
        return "timeline_steps"
    if len(bullets) >= 2:
        return "split_callout"
    return "content_bullet"


def _detect_interactive_widget(title: str, bullets: list[str]) -> str | None:
    lowered = f"{title} {' '.join(bullets)}".lower()
    for keyword in _INTERACTIVE_KEYWORDS:
        if keyword in lowered:
            return keyword
    return None


def _parse_markdown_sections(raw_content: str, fallback_title: str) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    current_title = fallback_title
    current_bullets: list[str] = []

    for raw_line in raw_content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == "---":
            if current_bullets or current_title:
                sections.append({"title": current_title, "bullets": current_bullets})
                current_title = f"Slide {len(sections) + 1}"
                current_bullets = []
            continue
        if line.startswith("#"):
            if sections or current_bullets:
                sections.append({"title": current_title, "bullets": current_bullets})
                current_bullets = []
            current_title = line.lstrip("#").strip() or f"Slide {len(sections) + 1}"
            continue
        current_bullets.append(_BULLET_RE.sub("", line).strip())

    if current_bullets or current_title:
        sections.append({"title": current_title, "bullets": current_bullets})
    return sections


def _parse_pptx_outline_sections(raw_content: str, fallback_title: str) -> list[dict[str, Any]]:
    stripped = raw_content.strip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
            items = parsed.get("slides", []) if isinstance(parsed, dict) else parsed
            if isinstance(items, list):
                sections: list[dict[str, Any]] = []
                for idx, item in enumerate(items):
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title") or f"Slide {idx + 1}").strip()
                    raw_bullets = item.get("bullets") or item.get("points") or []
                    bullets = [str(b).strip() for b in raw_bullets if str(b).strip()]
                    if not bullets and item.get("body"):
                        bullets = [str(item["body"]).strip()]
                    sections.append({"title": title, "bullets": bullets})
                if sections:
                    return sections
        except json.JSONDecodeError:
            pass

    sections = []
    current_title = fallback_title
    current_bullets: list[str] = []
    for raw_line in raw_content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == "---":
            if current_bullets or current_title:
                sections.append({"title": current_title, "bullets": current_bullets})
                current_title = f"Slide {len(sections) + 1}"
                current_bullets = []
            continue
        if _SLIDE_HEADER_RE.match(line):
            if sections or current_bullets:
                sections.append({"title": current_title, "bullets": current_bullets})
                current_bullets = []
            current_title = re.sub(r"^(?:slide\s*\d+\s*[:\-]|#{1,3}\s+)", "", line, flags=re.IGNORECASE).strip()
            current_title = current_title or f"Slide {len(sections) + 1}"
            continue
        current_bullets.append(_BULLET_RE.sub("", line).strip())

    if current_bullets or current_title:
        sections.append({"title": current_title, "bullets": current_bullets})
    return sections


def _parse_notion_blocks(raw_content: str, fallback_title: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError:
        return _parse_markdown_sections(raw_content, fallback_title)

    blocks = parsed.get("blocks", []) if isinstance(parsed, dict) else parsed
    if not isinstance(blocks, list):
        return _parse_markdown_sections(raw_content, fallback_title)

    sections: list[dict[str, Any]] = []
    current_title = fallback_title
    current_bullets: list[str] = []

    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "paragraph").lower()
        text = str(block.get("text") or block.get("content") or "").strip()
        if not text:
            rich = block.get("rich_text")
            if isinstance(rich, list):
                text = " ".join(
                    str(seg.get("plain_text") or seg.get("text") or "").strip()
                    for seg in rich
                    if isinstance(seg, dict)
                ).strip()
        if not text:
            continue
        if btype in {"heading_1", "heading_2", "heading_3"}:
            if sections or current_bullets:
                sections.append({"title": current_title, "bullets": current_bullets})
                current_bullets = []
            current_title = text
            continue
        current_bullets.append(text)

    if current_bullets or current_title:
        sections.append({"title": current_title, "bullets": current_bullets})
    return sections


def normalize_to_interactive_slides(
    source_format: SourceFormat,
    raw_content: str,
    deck_title: str,
) -> list[dict[str, Any]]:
    """Normalize Markdown, PPTX outline, or Notion blocks into typed interactive slides."""
    if source_format == "markdown":
        raw_sections = _parse_markdown_sections(raw_content, deck_title)
    elif source_format == "pptx_outline":
        raw_sections = _parse_pptx_outline_sections(raw_content, deck_title)
    else:
        raw_sections = _parse_notion_blocks(raw_content, deck_title)

    if not raw_sections:
        raw_sections = [{"title": deck_title, "bullets": ["Overview"]}]

    slides: list[dict[str, Any]] = []
    for idx, section in enumerate(raw_sections[:100]):
        title = str(section.get("title") or f"Slide {idx + 1}").strip()
        bullets = [str(b).strip() for b in section.get("bullets", []) if str(b).strip()][:12]
        interactive_type = _detect_interactive_widget(title, bullets)
        layout = _classify_layout(idx, title, bullets, interactive_type)
        slides.append(
            {
                "slide_index": idx,
                "title": title,
                "layout": layout,
                "bullets": bullets,
                "interactive_widget": interactive_type,
                "hydration_priority": "critical" if idx < 2 else "deferred",
            }
        )
    return slides


def score_lcp_hydration_budget(
    *,
    slide_count: int,
    interactive_widget_count: int,
    total_bullet_count: int,
) -> dict[str, Any]:
    """Compute LCP < 1200ms hydration budget scoring and recommended hydration strategy."""
    base_ssr_ms = 240.0
    slide_cost_ms = slide_count * 18.0
    widget_cost_ms = interactive_widget_count * 42.0
    density_cost_ms = total_bullet_count * 3.5

    raw_eager_ms = base_ssr_ms + slide_cost_ms + widget_cost_ms + density_cost_ms
    # Progressive island hydration defers below-the-fold slides beyond the first 2.
    deferred_slides = max(0, slide_count - 2)
    progressive_ms = base_ssr_ms + (min(slide_count, 2) * 18.0) + (deferred_slides * 4.0) + min(widget_cost_ms, 180.0) + (density_cost_ms * 0.25)

    use_progressive = raw_eager_ms >= LCP_HYDRATION_BUDGET_MS
    estimated_lcp_ms = round(progressive_ms if use_progressive else raw_eager_ms, 2)
    within_budget = estimated_lcp_ms < LCP_HYDRATION_BUDGET_MS
    headroom_ms = round(LCP_HYDRATION_BUDGET_MS - estimated_lcp_ms, 2)
    score = round(max(0.0, min(100.0, (LCP_HYDRATION_BUDGET_MS / max(estimated_lcp_ms, 1.0)) * 55.0 + (20.0 if within_budget else 0.0))), 2)

    return {
        "budget_ms": LCP_HYDRATION_BUDGET_MS,
        "estimated_lcp_ms": estimated_lcp_ms,
        "eager_estimate_ms": round(raw_eager_ms, 2),
        "headroom_ms": headroom_ms,
        "within_budget": within_budget,
        "hydration_strategy": "progressive_island" if use_progressive else "eager_ssr",
        "score": score,
    }


def _compute_template_quality_score(
    slides: list[dict[str, Any]],
    lcp_report: dict[str, Any],
) -> float:
    if not slides:
        return 0.0
    layouts = {s["layout"] for s in slides}
    with_bullets = sum(1 for s in slides if s["bullets"])
    with_widgets = sum(1 for s in slides if s["interactive_widget"])

    structure_pts = min(40.0, (with_bullets / len(slides)) * 40.0)
    diversity_pts = min(25.0, len(layouts) * 6.25)
    interactivity_pts = min(15.0, with_widgets * 5.0)
    lcp_pts = 20.0 if lcp_report["within_budget"] else 8.0
    return round(min(100.0, structure_pts + diversity_pts + interactivity_pts + lcp_pts), 2)


def _serialize_template(row: RjGammaImportedTemplateF19) -> dict[str, Any]:
    return {
        "id": row.id,
        "progress_id": row.progress_id,
        "template_slug": row.template_slug,
        "slide_count": row.slide_count,
        "quality_score": row.quality_score,
        "structure": json.loads(row.structure_json),
        "created_at": row.created_at,
    }


def _serialize_progress(
    row: RjGammaOnboardingProgressF19,
    templates: list[RjGammaImportedTemplateF19],
) -> dict[str, Any]:
    payload = json.loads(row.payload_json)
    next_stage = NEXT_STAGE_MAP.get(row.current_stage)
    checksum_valid = _verify_audit_checksum(row)

    data = {
        "resource_id": row.id,
        "progress_id": row.id,
        "tenant_id": row.tenant_id,
        "status": row.status,
        "version": row.version,
        "current_stage": row.current_stage,
        "next_stage": next_stage,
        "allowed_stages": list(STAGE_ORDER),
        "source_format": row.source_format,
        "deck_title": payload.get("deck_title", ""),
        "target_template_family": payload.get("target_template_family", ""),
        "lcp_budget": payload.get("lcp_budget", {}),
        "stage_history": payload.get("stage_history", []),
        "notes": payload.get("notes"),
        "template_count": len(templates),
        "templates": [_serialize_template(t) for t in templates],
        "audit_checksum": row.audit_checksum,
        "checksum_valid": checksum_valid,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    evt = build_cloudevent(
        event_type=EVENT_TYPE,
        source=EVENT_SOURCE,
        subject=f"onboarding/{row.id}",
        tenant_id=row.tenant_id,
        data={
            "progress_id": row.id,
            "current_stage": row.current_stage,
            "status": row.status,
            "version": row.version,
            "source_format": row.source_format,
            "template_count": len(templates),
            "lcp_within_budget": bool(payload.get("lcp_budget", {}).get("within_budget", False)),
        },
        event_id=f"evt_{row.id}_v{row.version}",
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "event_type": EVENT_TYPE,
        **data,
        "cloudevent": evt,
    }


class OnboardingImporterService:
    """Async SQLAlchemy service for R30-F19 onboarding progress and interactive templates."""

    async def _get_owned_row(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        progress_id: str,
    ) -> RjGammaOnboardingProgressF19:
        stmt = select(RjGammaOnboardingProgressF19).where(
            RjGammaOnboardingProgressF19.id == progress_id,
            RjGammaOnboardingProgressF19.tenant_id == tenant_id,
        )
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise F19DomainError(
                "R30_NOT_FOUND",
                "Onboarding progress record not found.",
                http_status=404,
            )
        return row

    async def _get_templates(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        progress_id: str,
    ) -> list[RjGammaImportedTemplateF19]:
        stmt = (
            select(RjGammaImportedTemplateF19)
            .where(
                RjGammaImportedTemplateF19.progress_id == progress_id,
                RjGammaImportedTemplateF19.tenant_id == tenant_id,
            )
            .order_by(RjGammaImportedTemplateF19.created_at.asc())
        )
        return list((await session.execute(stmt)).scalars().all())

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: OnboardingImportCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if F19_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F19DomainError(
                "R30_CIRCUIT_OPEN",
                "Onboarding importer circuit breaker is open for this tenant.",
                http_status=503,
            )

        request_hash = _compute_request_hash(req)
        existing_stmt = select(RjGammaOnboardingProgressF19).where(
            RjGammaOnboardingProgressF19.tenant_id == tenant_id,
            RjGammaOnboardingProgressF19.idempotency_key == idempotency_key,
        )
        existing = (await session.execute(existing_stmt)).scalar_one_or_none()
        if existing is not None:
            if existing.request_hash != request_hash:
                raise F19DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key was already used with a different payload.",
                    http_status=409,
                )
            templates = await self._get_templates(
                session,
                tenant_id=tenant_id,
                progress_id=existing.id,
            )
            return _serialize_progress(existing, templates), False

        slides = normalize_to_interactive_slides(
            req.source_format,
            req.raw_content,
            req.deck_title,
        )
        total_bullets = sum(len(s["bullets"]) for s in slides)
        detected_widgets = sum(1 for s in slides if s["interactive_widget"])
        lcp_budget = score_lcp_hydration_budget(
            slide_count=len(slides),
            interactive_widget_count=max(detected_widgets, req.interactive_widgets_requested),
            total_bullet_count=total_bullets,
        )
        quality_score = _compute_template_quality_score(slides, lcp_budget)

        now = _utc_now()
        progress_id = f"onb_{uuid.uuid4().hex[:20]}"
        payload = {
            "deck_title": req.deck_title,
            "target_template_family": req.target_template_family,
            "interactive_widgets_requested": req.interactive_widgets_requested,
            "lcp_budget": lcp_budget,
            "stage_history": [{"stage": "UPLOAD", "at": now, "note": "Initial import created."}],
            "notes": req.notes,
        }
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        audit_checksum = _compute_audit_checksum(
            progress_id=progress_id,
            tenant_id=tenant_id,
            status="ACTIVE",
            version=1,
            current_stage="UPLOAD",
            source_format=req.source_format,
            payload_json=payload_json,
        )

        row = RjGammaOnboardingProgressF19(
            id=progress_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status="ACTIVE",
            version=1,
            current_stage="UPLOAD",
            source_format=req.source_format,
            payload_json=payload_json,
            audit_checksum=audit_checksum,
            created_at=now,
            updated_at=now,
        )
        session.add(row)

        primary_slug = _slugify(f"{req.target_template_family}-{req.deck_title}")
        primary_tpl = RjGammaImportedTemplateF19(
            id=f"tpl_{uuid.uuid4().hex[:20]}",
            progress_id=progress_id,
            tenant_id=tenant_id,
            template_slug=primary_slug,
            slide_count=len(slides),
            quality_score=quality_score,
            structure_json=json.dumps(
                {
                    "family": req.target_template_family,
                    "source_format": req.source_format,
                    "hydration_strategy": lcp_budget["hydration_strategy"],
                    "slides": slides,
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
            created_at=now,
        )
        session.add(primary_tpl)

        await session.commit()
        await session.refresh(row)
        await session.refresh(primary_tpl)
        F19_CIRCUIT_BREAKER.record_success(tenant_id)
        return _serialize_progress(row, [primary_tpl]), True

    async def list_progress(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        status_filter: str | None = None,
        stage_filter: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        stmt = (
            select(RjGammaOnboardingProgressF19)
            .where(RjGammaOnboardingProgressF19.tenant_id == tenant_id)
            .order_by(RjGammaOnboardingProgressF19.created_at.desc())
            .limit(limit)
        )
        if status_filter:
            stmt = stmt.where(RjGammaOnboardingProgressF19.status == status_filter.strip().upper())
        if stage_filter:
            stmt = stmt.where(RjGammaOnboardingProgressF19.current_stage == stage_filter.strip().upper())
        rows = list((await session.execute(stmt)).scalars().all())
        items = []
        for row in rows:
            templates = await self._get_templates(
                session,
                tenant_id=tenant_id,
                progress_id=row.id,
            )
            items.append(_serialize_progress(row, templates))
        return {
            "schema_version": SCHEMA_VERSION,
            "count": len(items),
            "items": items,
        }

    async def get_progress(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        progress_id: str,
    ) -> dict[str, Any]:
        row = await self._get_owned_row(session, tenant_id=tenant_id, progress_id=progress_id)
        templates = await self._get_templates(session, tenant_id=tenant_id, progress_id=row.id)
        return _serialize_progress(row, templates)

    async def patch_progress(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        progress_id: str,
        req: OnboardingProgressPatchRequest,
    ) -> dict[str, Any]:
        row = await self._get_owned_row(session, tenant_id=tenant_id, progress_id=progress_id)
        if row.version != req.expected_version:
            raise F19DomainError(
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version} does not match current version {row.version}.",
                http_status=409,
                details={"current_version": row.version},
            )

        payload = json.loads(row.payload_json)
        if req.deck_title is not None:
            payload["deck_title"] = req.deck_title.strip()
        if req.target_template_family is not None:
            payload["target_template_family"] = req.target_template_family.strip()
        if req.notes is not None:
            payload["notes"] = req.notes
        if req.status is not None:
            row.status = req.status

        row.version += 1
        row.payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        row.updated_at = _utc_now()
        row.audit_checksum = _compute_audit_checksum(
            progress_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            current_stage=row.current_stage,
            source_format=row.source_format,
            payload_json=row.payload_json,
        )
        await session.commit()
        await session.refresh(row)
        templates = await self._get_templates(session, tenant_id=tenant_id, progress_id=row.id)
        return _serialize_progress(row, templates)

    async def advance_stage(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        progress_id: str,
        req: OnboardingAdvanceRequest,
    ) -> dict[str, Any]:
        row = await self._get_owned_row(session, tenant_id=tenant_id, progress_id=progress_id)
        if row.version != req.expected_version:
            raise F19DomainError(
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version} does not match current version {row.version}.",
                http_status=409,
                details={"current_version": row.version},
            )

        expected_next = NEXT_STAGE_MAP.get(row.current_stage)
        if expected_next is None:
            raise F19DomainError(
                "F19_INVALID_STAGE_TRANSITION",
                f"Cannot advance from terminal stage {row.current_stage}.",
                http_status=409,
                details={"current_stage": row.current_stage, "allowed_next": None},
            )
        if req.target_stage is not None and req.target_stage != expected_next:
            raise F19DomainError(
                "F19_INVALID_STAGE_TRANSITION",
                f"Invalid stage transition from {row.current_stage} to {req.target_stage}.",
                http_status=409,
                details={
                    "current_stage": row.current_stage,
                    "requested_stage": req.target_stage,
                    "allowed_next": expected_next,
                },
            )

        now = _utc_now()
        payload = json.loads(row.payload_json)
        history = list(payload.get("stage_history", []))
        history.append(
            {
                "from_stage": row.current_stage,
                "stage": expected_next,
                "at": now,
                "note": req.operator_note or f"Advanced to {expected_next}.",
            }
        )
        payload["stage_history"] = history

        row.current_stage = expected_next
        if expected_next == "INTERACTIVE_READY":
            row.status = "COMPLETED"
        row.version += 1
        row.payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        row.updated_at = now
        row.audit_checksum = _compute_audit_checksum(
            progress_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            current_stage=row.current_stage,
            source_format=row.source_format,
            payload_json=row.payload_json,
        )
        await session.commit()
        await session.refresh(row)
        templates = await self._get_templates(session, tenant_id=tenant_id, progress_id=row.id)
        return _serialize_progress(row, templates)

    async def delete_progress(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        progress_id: str,
    ) -> dict[str, Any]:
        row = await self._get_owned_row(session, tenant_id=tenant_id, progress_id=progress_id)
        await session.execute(
            delete(RjGammaImportedTemplateF19).where(
                RjGammaImportedTemplateF19.progress_id == row.id,
                RjGammaImportedTemplateF19.tenant_id == tenant_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "deleted": True,
            "progress_id": progress_id,
        }
