"""Layer 2 production domain engine for R30-F30 (R34 Neural OCR & R43 Attachment Ingestion)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f30_neural_ocr import RjGammaOcrBlockF30, RjGammaOcrExtractionJobF30
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.pdf.ops.http.v1"
EVENT_TYPE = "com.atelier.r30.r34_neural_ocr_r43_attachment_ingestion.v1"
OCR_SLA_MS_PER_PAGE = 180.0
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/webp",
    "text/plain",
    "text/csv",
}


class F30DomainError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _signing_secret() -> bytes:
    env_mode = (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or os.getenv("ENV") or "").strip().lower()
    raw = os.getenv("RJ_GAMMA_SIGNING_SECRET") or os.getenv("RJ_GAMMA_AUTH_SECRET")
    if raw and len(raw.strip()) >= 16:
        return raw.strip().encode("utf-8")
    if env_mode == "production":
        raise F30DomainError(500, "R30_F30_SECRET_UNCONFIGURED", "RJ_GAMMA_SIGNING_SECRET is required in production.")
    return b"rj-gamma-dev-nonprod-f30-key-32b"


def compute_hmac_checksum(tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(expected: str, tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
    return hmac.compare_digest(expected, actual)


class TenantCircuitBreaker:
    def __init__(self, threshold: int = 5, window_seconds: float = 30.0) -> None:
        self.threshold = threshold
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        q = self._failures[tenant_id]
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        return q

    def is_open(self, tenant_id: str) -> bool:
        return len(self._prune(tenant_id, time.monotonic())) >= self.threshold

    def record_failure(self, tenant_id: str) -> None:
        now = time.monotonic()
        q = self._prune(tenant_id, now)
        q.append(now)

    def reset(self, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._failures.clear()
        else:
            self._failures.pop(tenant_id, None)


class TenantTokenBucketLimiter:
    def __init__(self, capacity: int = 60, refill_per_sec: float = 30.0) -> None:
        self.capacity = float(capacity)
        self.refill_per_sec = refill_per_sec
        self._state: dict[str, tuple[float, float]] = {}

    def allow(self, tenant_id: str) -> bool:
        now = time.monotonic()
        tokens, last = self._state.get(tenant_id, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.refill_per_sec)
        if tokens < 1.0:
            self._state[tenant_id] = (tokens, now)
            return False
        self._state[tenant_id] = (tokens - 1.0, now)
        return True

    def reset(self) -> None:
        self._state.clear()


F30_CIRCUIT_BREAKER = TenantCircuitBreaker()
F30_RATE_LIMITER = TenantTokenBucketLimiter()


class OcrCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=256)
    mime_type: str = Field(default="application/pdf", max_length=128)
    raw_text_pages: list[str] = Field(min_length=1, max_length=50)
    preferred_engine: Literal["auto", "tesseract", "surya", "paddle", "minicpm_v"] = "auto"
    min_confidence: float = Field(default=0.80, ge=0.1, le=0.99)


class OcrPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: Literal["QUEUED", "COMPLETED", "REVIEW_REQUIRED", "ARCHIVED"] | None = None
    ocr_engine: Literal["tesseract", "surya", "paddle", "minicpm_v"] | None = None


class OcrExtractAppendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    additional_page_text: str = Field(min_length=1, max_length=20000)


def _route_ocr_engine(preferred: str, pages: list[str], degraded: bool) -> tuple[str, float]:
    if degraded:
        return "tesseract", 0.78
    if preferred != "auto":
        scores = {"tesseract": 0.86, "surya": 0.93, "paddle": 0.91, "minicpm_v": 0.97}
        return preferred, scores[preferred]
    combined = "\n".join(pages)
    if "|" in combined or "\t" in combined:
        return "surya", 0.94
    if len(combined) > 1500:
        return "paddle", 0.92
    return "tesseract", 0.89


def extract_blocks_and_markdown(pages: list[str], base_conf: float) -> tuple[list[dict[str, Any]], str]:
    blocks: list[dict[str, Any]] = []
    md_sections: list[str] = []
    for p_idx, page_text in enumerate(pages, start=1):
        md_sections.append(f"## Page {p_idx}")
        lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
        y_cursor = 24
        table_rows: list[list[str]] = []
        for ln in lines:
            if "|" in ln:
                cells = [c.strip() for c in ln.strip("|").split("|")]
                table_rows.append(cells)
                blocks.append(
                    {
                        "page_number": p_idx,
                        "block_type": "table_row",
                        "text_content": ln,
                        "bbox": [20, y_cursor, 560, 22],
                        "confidence": round(min(0.99, base_conf + 0.02), 4),
                    }
                )
            else:
                if table_rows:
                    md_sections.append(_format_md_table(table_rows))
                    table_rows = []
                md_sections.append(ln)
                blocks.append(
                    {
                        "page_number": p_idx,
                        "block_type": "paragraph",
                        "text_content": ln,
                        "bbox": [20, y_cursor, 560, 28],
                        "confidence": round(base_conf, 4),
                    }
                )
            y_cursor += 32
        if table_rows:
            md_sections.append(_format_md_table(table_rows))
    return blocks, "\n\n".join(md_sections) + "\n"


def _format_md_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    norm = [r + [""] * (col_count - len(r)) for r in rows]
    header = "| " + " | ".join(norm[0]) + " |"
    sep = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(r) + " |" for r in norm[1:]]
    return "\n".join([header, sep, *body])


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f30",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize_job(job: RjGammaOcrExtractionJobF30, blocks: list[RjGammaOcrBlockF30], elapsed_ms: float = 0.0) -> dict[str, Any]:
    per_page_ms = elapsed_ms / max(1, job.page_count)
    return {
        "schema_version": SCHEMA_VERSION,
        "id": job.id,
        "job_id": job.id,
        "tenant_id": job.tenant_id,
        "status": job.status,
        "version": job.version,
        "filename": job.filename,
        "mime_type": job.mime_type,
        "ocr_engine": job.ocr_engine,
        "page_count": job.page_count,
        "avg_confidence": job.avg_confidence,
        "doc_sha256": job.doc_sha256,
        "markdown_output": job.markdown_output,
        "blocks": [
            {
                "id": b.id,
                "page_number": b.page_number,
                "block_type": b.block_type,
                "text_content": b.text_content,
                "bbox": json.loads(b.bbox_json),
                "confidence": b.confidence,
            }
            for b in blocks
        ],
        "audit_checksum": job.audit_checksum,
        "degraded_fallback_used": job.degraded_fallback_used,
        "sla_ms_per_page": round(per_page_ms, 3),
        "sla_ok": per_page_ms < OCR_SLA_MS_PER_PAGE,
        "cloudevent": build_cloudevent(
            f"evt-{job.id}-v{job.version}",
            job.tenant_id,
            job.id,
            {"job_id": job.id, "ocr_engine": job.ocr_engine, "page_count": job.page_count},
        ),
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }


class NeuralOcrProductionService:
    async def create_job(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: OcrCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F30_RATE_LIMITER.allow(tenant_id):
            raise F30DomainError(429, "R30_F30_RATE_LIMITED", "Per-tenant OCR rate limit exceeded.")
        if req.mime_type not in ALLOWED_MIME_TYPES:
            raise F30DomainError(400, "R30_F30_UNSUPPORTED_MIME", f"Unsupported MIME type '{req.mime_type}'.")

        existing = (
            await session.execute(
                select(RjGammaOcrExtractionJobF30).where(
                    RjGammaOcrExtractionJobF30.tenant_id == tenant_id,
                    RjGammaOcrExtractionJobF30.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            blks = (
                await session.execute(
                    select(RjGammaOcrBlockF30).where(
                        RjGammaOcrBlockF30.tenant_id == tenant_id,
                        RjGammaOcrBlockF30.job_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_job(existing, list(blks)), False

        t0 = time.perf_counter()
        degraded = F30_CIRCUIT_BREAKER.is_open(tenant_id)
        engine, base_conf = _route_ocr_engine(req.preferred_engine, req.raw_text_pages, degraded)
        blocks_data, md_out = extract_blocks_and_markdown(req.raw_text_pages, base_conf)
        avg_conf = round(sum(b["confidence"] for b in blocks_data) / max(1, len(blocks_data)), 4)
        status = "REVIEW_REQUIRED" if avg_conf < req.min_confidence else "COMPLETED"

        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        doc_sha256 = hashlib.sha256("\n".join(req.raw_text_pages).encode("utf-8")).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        job_id = f"ocr-{uuid.uuid4().hex[:12]}"

        job = RjGammaOcrExtractionJobF30(
            id=job_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=status,
            version=1,
            filename=req.filename,
            mime_type=req.mime_type,
            ocr_engine=engine,
            page_count=len(req.raw_text_pages),
            avg_confidence=avg_conf,
            doc_sha256=doc_sha256,
            markdown_output=md_out,
            payload_json=canonical,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(job)
        orm_blocks: list[RjGammaOcrBlockF30] = []
        for idx, b in enumerate(blocks_data):
            blk = RjGammaOcrBlockF30(
                id=f"blk-{job_id}-{idx}",
                job_id=job_id,
                tenant_id=tenant_id,
                page_number=b["page_number"],
                block_type=b["block_type"],
                text_content=b["text_content"],
                bbox_json=json.dumps(b["bbox"]),
                confidence=b["confidence"],
                created_at=now_iso,
            )
            session.add(blk)
            orm_blocks.append(blk)
        await session.commit()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return _serialize_job(job, orm_blocks, elapsed_ms), True

    async def list_jobs(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaOcrExtractionJobF30).where(RjGammaOcrExtractionJobF30.tenant_id == tenant_id)
            )
        ).scalars().all()
        return [_serialize_job(r, []) for r in rows]

    async def get_job(self, session: AsyncSession, *, tenant_id: str, job_id: str) -> dict[str, Any]:
        job = (
            await session.execute(
                select(RjGammaOcrExtractionJobF30).where(
                    RjGammaOcrExtractionJobF30.id == job_id,
                    RjGammaOcrExtractionJobF30.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if job is None:
            raise F30DomainError(404, "R30_F30_NOT_FOUND", f"OCR job '{job_id}' not found.")
        blks = (
            await session.execute(
                select(RjGammaOcrBlockF30).where(
                    RjGammaOcrBlockF30.tenant_id == tenant_id,
                    RjGammaOcrBlockF30.job_id == job_id,
                )
            )
        ).scalars().all()
        return _serialize_job(job, list(blks))

    async def patch_job(
        self, session: AsyncSession, *, tenant_id: str, job_id: str, req: OcrPatchRequest
    ) -> dict[str, Any]:
        job = (
            await session.execute(
                select(RjGammaOcrExtractionJobF30).where(
                    RjGammaOcrExtractionJobF30.id == job_id,
                    RjGammaOcrExtractionJobF30.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if job is None:
            raise F30DomainError(404, "R30_F30_NOT_FOUND", f"OCR job '{job_id}' not found.")
        if job.version != req.expected_version:
            raise F30DomainError(
                409,
                "R30_F30_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {job.version}.",
            )
        if req.status is not None:
            job.status = req.status
        if req.ocr_engine is not None:
            job.ocr_engine = req.ocr_engine
        job.version += 1
        job.updated_at = datetime.now(UTC).isoformat()
        job.audit_checksum = compute_hmac_checksum(tenant_id, job.idempotency_key, job.status, job.payload_hash)
        session.add(job)
        await session.commit()
        return await self.get_job(session, tenant_id=tenant_id, job_id=job_id)

    async def append_page_extraction(
        self, session: AsyncSession, *, tenant_id: str, job_id: str, req: OcrExtractAppendRequest
    ) -> dict[str, Any]:
        job = (
            await session.execute(
                select(RjGammaOcrExtractionJobF30).where(
                    RjGammaOcrExtractionJobF30.id == job_id,
                    RjGammaOcrExtractionJobF30.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if job is None:
            raise F30DomainError(404, "R30_F30_NOT_FOUND", f"OCR job '{job_id}' not found.")
        t0 = time.perf_counter()
        blocks_data, md_out = extract_blocks_and_markdown([req.additional_page_text], job.avg_confidence)
        next_page = job.page_count + 1
        now_iso = datetime.now(UTC).isoformat()
        for idx, b in enumerate(blocks_data):
            session.add(
                RjGammaOcrBlockF30(
                    id=f"blk-{job_id}-p{next_page}-{idx}-{uuid.uuid4().hex[:6]}",
                    job_id=job_id,
                    tenant_id=tenant_id,
                    page_number=next_page,
                    block_type=b["block_type"],
                    text_content=b["text_content"],
                    bbox_json=json.dumps(b["bbox"]),
                    confidence=b["confidence"],
                    created_at=now_iso,
                )
            )
        job.page_count = next_page
        job.markdown_output = job.markdown_output + "\n" + md_out.replace("## Page 1", f"## Page {next_page}", 1)
        job.version += 1
        job.updated_at = now_iso
        job.audit_checksum = compute_hmac_checksum(tenant_id, job.idempotency_key, job.status, job.payload_hash)
        session.add(job)
        await session.commit()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        result = await self.get_job(session, tenant_id=tenant_id, job_id=job_id)
        result["sla_ms_per_page"] = round(elapsed_ms, 3)
        result["sla_ok"] = elapsed_ms < OCR_SLA_MS_PER_PAGE
        return result

    async def delete_job(self, session: AsyncSession, *, tenant_id: str, job_id: str) -> dict[str, Any]:
        job = (
            await session.execute(
                select(RjGammaOcrExtractionJobF30).where(
                    RjGammaOcrExtractionJobF30.id == job_id,
                    RjGammaOcrExtractionJobF30.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if job is None:
            raise F30DomainError(404, "R30_F30_NOT_FOUND", f"OCR job '{job_id}' not found.")
        await session.execute(
            delete(RjGammaOcrBlockF30).where(
                RjGammaOcrBlockF30.tenant_id == tenant_id,
                RjGammaOcrBlockF30.job_id == job_id,
            )
        )
        await session.delete(job)
        await session.commit()
        return {"deleted": True, "job_id": job_id, "schema_version": SCHEMA_VERSION}
