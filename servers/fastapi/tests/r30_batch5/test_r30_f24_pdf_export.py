"""Comprehensive positive & negative regression tests for R30-F24 (R01 Deterministic PDF & Branded Report Export)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch5.r30_f24_router import API_V2_R30_F24_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch5.r30_f24_pdf_export import (
    EVENT_TYPE,
    F24_CIRCUIT_BREAKER,
    F24_RATE_LIMITER,
    LAYOUT_COMPILE_SLA_MS,
    SCHEMA_VERSION,
    compile_deterministic_pdf,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f24_pdf_export import (  # noqa: F401
    RjGammaPdfExportArtifactF24,
    RjGammaPdfExportJobF24,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r01-deterministic-pdf-branded-report-export"


@pytest.fixture()
def f24_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f24-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f24-auth-secret-0123456789abcdef")
    F24_RATE_LIMITER.reset()
    F24_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f24_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F24_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f24_deterministic_pdf_compiler_and_sla() -> None:
    kwargs = {
        "report_title": "Annual Compliance Report",
        "pdf_standard": "PDF/A-2b+UA-2",
        "page_count": 4,
        "brand_palette": {
            "brand_theme_id": "corp-navy",
            "primary_hex": "#0f172a",
            "accent_hex": "#2563eb",
            "background_hex": "#ffffff",
        },
        "page_geometry": {"preset": "A4"},
        "sections": ["Executive Summary", "Audit Trail"],
    }
    first = compile_deterministic_pdf(**kwargs)
    second = compile_deterministic_pdf(**kwargs)

    assert first["content_sha256"] == second["content_sha256"]
    assert first["pdf_bytes"] == second["pdf_bytes"]
    assert first["pdf_bytes"].startswith(b"%PDF-1.7\n")
    assert first["compile_ms"] < LAYOUT_COMPILE_SLA_MS
    assert first["sla_ok"] is True


def test_f24_auth_rbac_missing_idempotency_and_validation(f24_client: TestClient) -> None:
    unauth = f24_client.post(BASE_URL, json={"report_title": "No Auth"})
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer = f24_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="i1"),
        json={"report_title": "Viewer Blocked"},
    )
    assert viewer.status_code == 403

    missing_idem = f24_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"report_title": "Missing Idem"},
    )
    assert missing_idem.status_code == 400

    bad_hex = f24_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="i-bad-hex"),
        json={
            "report_title": "Bad Color",
            "brand_palette": {"primary_hex": "not-a-hex"},
        },
    )
    assert bad_hex.status_code == 422

    bad_geo = f24_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="i-bad-geo"),
        json={
            "report_title": "Bad Geometry",
            "page_geometry": {
                "preset": "CUSTOM",
                "width_pt": 100.0,
                "height_pt": 100.0,
                "margin_left_pt": 60.0,
                "margin_right_pt": 60.0,
            },
        },
    )
    assert bad_geo.status_code == 422


def test_f24_lifecycle_render_idor_optimistic_lock_sse_delete_and_rate_limit(
    f24_client: TestClient,
) -> None:
    payload = {
        "report_title": "Q4 Board Deck Export",
        "pdf_standard": "PDF/A-2b",
        "page_count": 3,
        "brand_palette": {
            "brand_theme_id": "brand-alpha",
            "primary_hex": "#1E293B",
            "accent_hex": "#4F46E5",
            "background_hex": "#FFFFFF",
        },
        "page_geometry": {"preset": "LETTER"},
        "sections": ["Overview", "KPIs"],
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f24-001")

    created = f24_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "QUEUED"
    assert body["checksum_valid"] is True
    job_id = body["job_id"]

    replay = f24_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f24_client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "report_title": "Tampered Payload"},
    )
    assert conflict.status_code == 409

    listed = f24_client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    assert (
        f24_client.get(f"{BASE_URL}/{job_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code
        == 404
    )

    rendered1 = f24_client.post(
        f"{BASE_URL}/{job_id}/render",
        headers=_auth_headers("tenant-a", role="editor"),
    )
    assert rendered1.status_code == 200
    r1_body = rendered1.json()
    assert r1_body["status"] == "COMPLETED"
    assert r1_body["compile_sla_ok"] is True
    assert r1_body["artifact_deduplicated"] is False
    assert r1_body["pdf_header_preview"].startswith("%PDF-1.7")
    digest1 = r1_body["artifact"]["content_sha256"]

    rendered2 = f24_client.post(
        f"{BASE_URL}/{job_id}/render",
        headers=_auth_headers("tenant-a", role="editor"),
    )
    assert rendered2.status_code == 200
    r2_body = rendered2.json()
    assert r2_body["artifact_deduplicated"] is True
    assert r2_body["artifact"]["content_sha256"] == digest1

    assert (
        f24_client.patch(
            f"{BASE_URL}/{job_id}",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 99, "report_title": "Stale Update"},
        ).status_code
        == 409
    )

    patched = f24_client.patch(
        f"{BASE_URL}/{job_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": r2_body["version"], "report_title": "Q4 Board Deck Final"},
    )
    assert patched.status_code == 200
    assert patched.json()["report_title"] == "Q4 Board Deck Final"
    assert patched.json()["checksum_valid"] is True

    sse = f24_client.get(
        f"{BASE_URL}/{job_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    assert (
        f24_client.delete(f"{BASE_URL}/{job_id}", headers=_auth_headers("tenant-a", role="editor")).status_code
        == 403
    )
    deleted = f24_client.delete(
        f"{BASE_URL}/{job_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "DELETED"

    assert (
        f24_client.get(f"{BASE_URL}/{job_id}", headers=_auth_headers("tenant-a", role="viewer")).status_code
        == 404
    )

    F24_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f24_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json=payload,
    )
    assert rl.status_code == 429
