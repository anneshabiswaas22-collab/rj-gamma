"""Positive and negative regression tests for R30-F30 (R34 Neural OCR & R43 Attachment Ingestion)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch6.r30_f30_router import API_V2_R30_F30_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch6.r30_f30_neural_ocr import (
    F30_CIRCUIT_BREAKER,
    F30_RATE_LIMITER,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f30_neural_ocr import RjGammaOcrBlockF30, RjGammaOcrExtractionJobF30  # noqa: F401
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r34-neural-ocr-r43-attachment-ingestion"


@pytest.fixture()
def f30_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f30-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f30-sign-secret-0123456789abcdef")
    F30_CIRCUIT_BREAKER.reset()
    F30_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f30.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F30_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _hdrs(tenant_id: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(actor_id=f"u-{tenant_id}", tenant_id=tenant_id, roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f30_auth_rbac_validation_and_missing_idempotency(f30_client: TestClient) -> None:
    r401 = f30_client.post(BASE_URL, json={"filename": "a.pdf", "raw_text_pages": ["hello"]})
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f30_client.post(
        BASE_URL,
        headers=_hdrs(role="viewer", idem="f30-v1"),
        json={"filename": "a.pdf", "raw_text_pages": ["hello"]},
    )
    assert r403.status_code == 403

    r400 = f30_client.post(
        BASE_URL,
        headers=_hdrs(role="editor"),
        json={"filename": "a.pdf", "raw_text_pages": ["hello"]},
    )
    assert r400.status_code == 400

    bad_mime = f30_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f30-badmime"),
        json={"filename": "a.exe", "mime_type": "application/x-msdownload", "raw_text_pages": ["hello"]},
    )
    assert bad_mime.status_code == 400


def test_f30_lifecycle_table_extraction_markdown_export_idor_lock_sse_and_delete(f30_client: TestClient) -> None:
    payload = {
        "filename": "board-q4.pdf",
        "mime_type": "application/pdf",
        "raw_text_pages": ["Executive Summary\n| Metric | Value |\n| ARR | $5.8M |"],
        "preferred_engine": "auto",
    }
    r1 = f30_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f30-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    assert body["ocr_engine"] == "surya"
    assert "| ARR | $5.8M |" in body["markdown_output"]
    assert body["sla_ok"] is True
    job_id = body["job_id"]

    # Idempotent replay
    r2 = f30_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f30-idem-1"), json=payload)
    assert r2.status_code == 200
    assert r2.json()["job_id"] == job_id

    # Cross-tenant IDOR blocked
    idor = f30_client.get(f"{BASE_URL}/{job_id}", headers=_hdrs("tenant-b", "admin"))
    assert idor.status_code == 404

    # Markdown artifact download
    md = f30_client.get(f"{BASE_URL}/{job_id}/markdown", headers=_hdrs("tenant-a", "viewer"))
    assert md.status_code == 200
    assert "text/markdown" in md.headers.get("content-type", "")
    assert len(md.headers.get("x-artifact-sha256", "")) == 64
    assert "no-store" in md.headers.get("cache-control", "")

    # Append page extraction
    ext = f30_client.post(
        f"{BASE_URL}/{job_id}/extract",
        headers=_hdrs("tenant-a", "editor"),
        json={"additional_page_text": "Appendix: Forecast 2027"},
    )
    assert ext.status_code == 200
    assert ext.json()["page_count"] == 2
    assert ext.json()["version"] == 2

    # Optimistic lock conflict (409) & valid patch (200)
    stale = f30_client.patch(
        f"{BASE_URL}/{job_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "ARCHIVED"},
    )
    assert stale.status_code == 409
    ok_patch = f30_client.patch(
        f"{BASE_URL}/{job_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 2, "status": "ARCHIVED"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 3

    # SSE stream
    sse = f30_client.get(f"{BASE_URL}/{job_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert "com.atelier.r30.r34_neural_ocr_r43_attachment_ingestion.v1" in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    # Verify HMAC helper
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f30-idem-1", "ARCHIVED", "abc")

    # Cascading delete
    deleted = f30_client.delete(f"{BASE_URL}/{job_id}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200
    assert f30_client.get(f"{BASE_URL}/{job_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404
