"""Layer 2 production domain logic for R30-F02 (Prompt/Doc-to-Editable PPTX Engine)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f02_prompt_pptx import (
    RjGammaCoreF02State,
    RjGammaCoreF02UsageLedger,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlmodel import SQLModel

SCHEMA_VERSION: Literal["internal.core.v1"] = "internal.core.v1"
EVENT_TYPE: Literal["com.atelier.r30.prompt_doc_to_editable_pptx_engine.v1"] = (
    "com.atelier.r30.prompt_doc_to_editable_pptx_engine.v1"
)
GENESIS_CHECKSUM = "0" * 64
from core.r30_batch1.r30_runtime_controls import get_validated_signing_secret


class F02DomainError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


def _seal_secret() -> bytes:
    return get_validated_signing_secret("RJ_GAMMA_F02_SEAL_SECRET", "RJ_GAMMA_SIGNING_SECRET", "AUTH_SECRET_KEY")


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_f02_hmac(previous_checksum: str, tenant_id: str, idempotency_key: str, status: str, payload: dict[str, Any]) -> str:
    msg = f"{previous_checksum}|{tenant_id}|{idempotency_key}|{status}|{_canonical_json(payload)}".encode()
    return hmac.new(_seal_secret(), msg, hashlib.sha256).hexdigest()


class PromptToPptxSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=160)
    source_markdown: str = Field(min_length=10, max_length=64000)
    max_slides: int = Field(default=10, ge=1, le=50)
    theme_kit_id: str | None = Field(default=None, max_length=128)
    editable_xml_mode: bool = True


class PromptToPptxCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spec: PromptToPptxSpec
    correlation_id: str | None = None


class PromptToPptxPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=160)
    source_markdown: str = Field(min_length=10, max_length=64000)


def compile_markdown_to_editable_pptx_ast(spec: PromptToPptxSpec, *, degraded: bool = False) -> dict[str, Any]:
    """Deterministic zero-copy markdown chunker producing editable OOXML slide blueprints."""
    sections = [s.strip() for s in re.split(r"(?m)^#{1,3}\s+", spec.source_markdown) if s.strip()]
    if not sections:
        sections = [spec.source_markdown.strip()]
    sections = sections[: spec.max_slides]

    slides: list[dict[str, Any]] = []
    for idx, sec in enumerate(sections, start=1):
        lines = [ln.strip() for ln in sec.splitlines() if ln.strip()]
        heading = lines[0][:120] if lines else f"Slide {idx}"
        bullets = [ln.lstrip("-* ").strip() for ln in lines[1:6]] if len(lines) > 1 else [heading]
        slides.append(
            {
                "slide_index": idx,
                "layout": "title_and_content" if idx > 1 else "title_slide",
                "ooxml_shapes": [
                    {"shape_id": f"s{idx}_title", "type": "p:sp", "editable": True, "text": heading},
                    {"shape_id": f"s{idx}_body", "type": "p:sp", "editable": True, "paragraphs": bullets},
                ],
            }
        )
    word_count = len(spec.source_markdown.split())
    return {
        "schema_version": SCHEMA_VERSION,
        "deck_title": spec.title,
        "slide_count": len(slides),
        "editable_xml_mode": spec.editable_xml_mode,
        "fallback_mode": "deterministic_local_ooxml" if degraded else None,
        "tokens_estimated": max(10, word_count * 2),
        "slides": slides,
    }


class PromptToPptxEngineService:
    """R30-F02 service with deterministic cache-hit compilation, optimistic locking, and immutable usage accounting."""

    def __init__(self) -> None:
        self._degraded_tenants: set[str] = set()

    def set_tenant_degraded(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    async def compile_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: PromptToPptxCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        spec_dict = req.spec.model_dump(mode="json")
        payload_hash = hashlib.sha256(_canonical_json(spec_dict).encode()).hexdigest()
        cache_key = hashlib.sha256(f"{tenant_id}:{payload_hash}".encode()).hexdigest()

        existing = (
            await session.execute(
                select(RjGammaCoreF02State).where(
                    RjGammaCoreF02State.tenant_id == tenant_id,
                    RjGammaCoreF02State.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.payload_hash, payload_hash):
                raise F02DomainError("R30_IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with different payload.", 409)
            return self._serialize(existing, cache_hit=True, latency_ms=(time.perf_counter() - started) * 1000.0), False

        # Deterministic content-addressed cache lookup per tenant
        cached = (
            await session.execute(
                select(RjGammaCoreF02State).where(
                    RjGammaCoreF02State.tenant_id == tenant_id,
                    RjGammaCoreF02State.content_cache_key == cache_key,
                )
            )
        ).scalars().first()

        degraded = force_degraded or (tenant_id in self._degraded_tenants)
        if cached is not None:
            blueprint = json.loads(cached.payload_json)["blueprint"]
            cache_hit = True
        else:
            blueprint = compile_markdown_to_editable_pptx_ast(req.spec, degraded=degraded)
            cache_hit = False

        status = "DEGRADED_FALLBACK" if degraded else "COMPILED"
        now = datetime.now(UTC).isoformat()
        resource_id = f"f02_{uuid.uuid4().hex[:16]}"
        payload_doc = {"spec": spec_dict, "blueprint": blueprint}
        checksum = compute_f02_hmac(GENESIS_CHECKSUM, tenant_id, idempotency_key, status, payload_doc)

        row = RjGammaCoreF02State(
            id=resource_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=status,
            version=1,
            content_cache_key=cache_key,
            payload_hash=payload_hash,
            payload_json=_canonical_json(payload_doc),
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now,
            updated_at=now,
        )
        usage_row = RjGammaCoreF02UsageLedger(
            id=f"use_{uuid.uuid4().hex[:16]}",
            tenant_id=tenant_id,
            resource_id=resource_id,
            tokens_consumed=int(blueprint["tokens_estimated"]),
            slides_compiled=int(blueprint["slide_count"]),
            created_at=now,
        )
        session.add(row)
        session.add(usage_row)
        await session.commit()
        await session.refresh(row)
        return self._serialize(row, cache_hit=cache_hit, latency_ms=(time.perf_counter() - started) * 1000.0), True

    async def get_job(self, *, session: AsyncSession, tenant_id: str, job_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        row = (
            await session.execute(
                select(RjGammaCoreF02State).where(
                    RjGammaCoreF02State.id == job_id,
                    RjGammaCoreF02State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F02DomainError("R30_NOT_FOUND", f"PPTX job '{job_id}' not found.", 404)
        return self._serialize(row, cache_hit=False, latency_ms=(time.perf_counter() - started) * 1000.0)

    async def patch_job(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        job_id: str,
        req: PromptToPptxPatchRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = (
            await session.execute(
                select(RjGammaCoreF02State).where(
                    RjGammaCoreF02State.id == job_id,
                    RjGammaCoreF02State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F02DomainError("R30_NOT_FOUND", f"PPTX job '{job_id}' not found.", 404)
        if row.version != req.expected_version:
            raise F02DomainError("R30_VERSION_CONFLICT", "Optimistic version mismatch.", 409)
        old_doc = json.loads(row.payload_json)
        updated_spec = PromptToPptxSpec.model_validate(
            {**old_doc["spec"], "title": req.title, "source_markdown": req.source_markdown}
        )
        blueprint = compile_markdown_to_editable_pptx_ast(updated_spec, degraded=row.degraded_fallback_used)
        new_doc = {"spec": updated_spec.model_dump(mode="json"), "blueprint": blueprint}
        new_checksum = compute_f02_hmac(row.audit_checksum, tenant_id, row.idempotency_key, row.status, new_doc)
        row.version += 1
        row.payload_json = _canonical_json(new_doc)
        row.audit_checksum = new_checksum
        row.updated_at = datetime.now(UTC).isoformat()
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return self._serialize(row, cache_hit=False, latency_ms=(time.perf_counter() - started) * 1000.0)

    async def delete_job_preserving_usage(self, *, session: AsyncSession, tenant_id: str, job_id: str) -> dict[str, Any]:
        """Deletes the PPTX job while preserving immutable usage ledger accounting."""
        row = (
            await session.execute(
                select(RjGammaCoreF02State).where(
                    RjGammaCoreF02State.id == job_id,
                    RjGammaCoreF02State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F02DomainError("R30_NOT_FOUND", f"PPTX job '{job_id}' not found.", 404)
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "resource_id": job_id, "tenant_id": tenant_id}

    async def get_tenant_usage(self, *, session: AsyncSession, tenant_id: str) -> dict[str, Any]:
        total_tokens = (
            await session.execute(
                select(func.coalesce(func.sum(RjGammaCoreF02UsageLedger.tokens_consumed), 0)).where(
                    RjGammaCoreF02UsageLedger.tenant_id == tenant_id
                )
            )
        ).scalar_one()
        total_slides = (
            await session.execute(
                select(func.coalesce(func.sum(RjGammaCoreF02UsageLedger.slides_compiled), 0)).where(
                    RjGammaCoreF02UsageLedger.tenant_id == tenant_id
                )
            )
        ).scalar_one()
        return {
            "tenant_id": tenant_id,
            "total_tokens_consumed": int(total_tokens),
            "total_slides_compiled": int(total_slides),
        }

    @staticmethod
    def _serialize(row: RjGammaCoreF02State, *, cache_hit: bool, latency_ms: float) -> dict[str, Any]:
        doc = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "feature_id": "R30-F02",
            "resource_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "cache_hit": cache_hit,
            "audit_checksum": row.audit_checksum,
            "degraded_fallback_used": row.degraded_fallback_used,
            "server_latency_ms": round(latency_ms, 3),
            "spec": doc["spec"],
            "blueprint": doc["blueprint"],
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }


async def ensure_f02_tables(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
