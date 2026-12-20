"""Comprehensive positive & negative regression tests for R30-F19 (Zero-Friction Importer & Interactive Templates)."""

from __future__ import annotations

import asyncio
import json

import pytest
from api.v2.r30_batch4.r30_f19_router import API_V2_R30_F19_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch4.r30_f19_onboarding_importer import (
    EVENT_TYPE,
    F19_CIRCUIT_BREAKER,
    F19_RATE_LIMITER,
    LCP_HYDRATION_BUDGET_MS,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f19_onboarding_importer import (
    RjGammaImportedTemplateF19,
    RjGammaOnboardingProgressF19,
)
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/zero-friction-importer-interactive-templates"

SAMPLE_MARKDOWN = """# Executive Onboarding Deck
- Zero-friction import from Markdown
- Live interactive poll for stakeholders

## Revenue Metrics
- ARR grew 42% YoY
- Net dollar retention at 118%

## Q4 Rollout Timeline
- Upload source file
- Map interactive templates"""

SAMPLE_PPTX_OUTLINE = json.dumps(
    {
        "slides": [
            {"title": "Launch Overview", "bullets": ["Problem", "Solution"]},
            {"title": "Pricing Comparison vs Legacy", "bullets": ["Tier A", "Tier B"]},
        ]
    }
)

SAMPLE_NOTION_BLOCKS = json.dumps(
    {
        "blocks": [
            {"type": "heading_1", "text": "Product Strategy"},
            {"type": "bulleted_list_item", "text": "Interactive chart widgets"},
            {"type": "heading_2", "text": "Key KPI Metrics"},
            {"type": "paragraph", "text": "Activation rate improved by 27%"},
        ]
    }
)


@pytest.fixture()
def f19_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f19-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f19-auth-secret-0123456789abcdef")
    F19_RATE_LIMITER.reset()
    F19_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f19_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F19_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client, session_maker
    asyncio.run(engine.dispose())


def _auth_headers(
    tenant_id: str,
    role: str = "editor",
    idem: str | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    if extra:
        headers.update(extra)
    return headers


def test_f19_auth_rbac_and_idor_fail_closed(f19_env) -> None:
    client, _ = f19_env
    payload = {
        "deck_title": "Auth Deck",
        "source_format": "markdown",
        "raw_content": SAMPLE_MARKDOWN,
    }
    unauth = client.post(BASE_URL, json=payload)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="idem-v1"),
        json=payload,
    )
    assert viewer.status_code == 403

    mismatch = client.get(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", extra={"x-tenant-id": "tenant-b"}),
    )
    assert mismatch.status_code == 403

    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-idor"),
        json=payload,
    )
    assert created.status_code == 201
    progress_id = created.json()["progress_id"]

    assert client.get(f"{BASE_URL}/{progress_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code == 404
    assert (
        client.post(
            f"{BASE_URL}/{progress_id}/advance",
            headers=_auth_headers("tenant-b", role="editor"),
            json={"expected_version": 1, "target_stage": "ANALYZED"},
        ).status_code
        == 404
    )
    assert client.delete(f"{BASE_URL}/{progress_id}", headers=_auth_headers("tenant-b", role="admin")).status_code == 404


def test_f19_create_idempotency_formats_and_persistence(f19_env) -> None:
    client, session_maker = f19_env
    payload = {
        "deck_title": "Board Onboarding",
        "source_format": "markdown",
        "raw_content": SAMPLE_MARKDOWN,
    }
    missing_idem = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json=payload,
    )
    assert missing_idem.status_code == 400

    res1 = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-md-1"),
        json=payload,
    )
    assert res1.status_code == 201
    assert res1.headers.get("x-idempotent-replayed") == "false"
    body1 = res1.json()
    assert body1["schema_version"] == SCHEMA_VERSION
    assert body1["event_type"] == EVENT_TYPE
    assert body1["current_stage"] == "UPLOAD"
    assert body1["checksum_valid"] is True
    assert body1["lcp_budget"]["budget_ms"] == LCP_HYDRATION_BUDGET_MS
    assert body1["lcp_budget"]["within_budget"] is True
    assert body1["templates"][0]["slide_count"] == 3

    replay = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-md-1"),
        json=payload,
    )
    assert replay.status_code == 200
    assert replay.headers.get("x-idempotent-replayed") == "true"
    assert replay.json()["progress_id"] == body1["progress_id"]

    conflict = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-md-1"),
        json={**payload, "deck_title": "Mutated Title"},
    )
    assert conflict.status_code == 409

    pptx_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-pptx-1"),
        json={
            "deck_title": "PPTX Outline Deck",
            "source_format": "pptx_outline",
            "raw_content": SAMPLE_PPTX_OUTLINE,
        },
    )
    assert pptx_res.status_code == 201
    assert pptx_res.json()["templates"][0]["slide_count"] == 2

    notion_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-notion-1"),
        json={
            "deck_title": "Notion Deck",
            "source_format": "notion_blocks",
            "raw_content": SAMPLE_NOTION_BLOCKS,
        },
    )
    assert notion_res.status_code == 201
    assert notion_res.json()["templates"][0]["slide_count"] == 2

    async def _count_rows() -> tuple[int, int]:
        async with session_maker() as session:
            p_rows = (await session.execute(select(RjGammaOnboardingProgressF19))).scalars().all()
            t_rows = (await session.execute(select(RjGammaImportedTemplateF19))).scalars().all()
            return len(p_rows), len(t_rows)

    assert asyncio.run(_count_rows()) == (3, 3)


def test_f19_stage_state_machine_and_invalid_transitions(f19_env) -> None:
    client, _ = f19_env
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-s", role="editor", idem="idem-sm-1"),
        json={
            "deck_title": "State Machine Deck",
            "source_format": "markdown",
            "raw_content": SAMPLE_MARKDOWN,
        },
    )
    assert created.status_code == 201
    progress_id = created.json()["progress_id"]

    # Skip directly to INTERACTIVE_READY -> 409
    skip = client.post(
        f"{BASE_URL}/{progress_id}/advance",
        headers=_auth_headers("tenant-s", role="editor"),
        json={"expected_version": 1, "target_stage": "INTERACTIVE_READY"},
    )
    assert skip.status_code == 409
    assert skip.json()["code"] == "F19_INVALID_STAGE_TRANSITION"

    # Valid sequential advances
    s2 = client.post(
        f"{BASE_URL}/{progress_id}/advance",
        headers=_auth_headers("tenant-s", role="editor"),
        json={"expected_version": 1, "target_stage": "ANALYZED"},
    )
    assert s2.status_code == 200
    assert s2.json()["current_stage"] == "ANALYZED"
    assert s2.json()["version"] == 2

    # Regress back to UPLOAD -> 409
    regress = client.post(
        f"{BASE_URL}/{progress_id}/advance",
        headers=_auth_headers("tenant-s", role="editor"),
        json={"expected_version": 2, "target_stage": "UPLOAD"},
    )
    assert regress.status_code == 409

    # Stale expected_version -> 409
    stale = client.post(
        f"{BASE_URL}/{progress_id}/advance",
        headers=_auth_headers("tenant-s", role="editor"),
        json={"expected_version": 1, "target_stage": "TEMPLATE_MAPPED"},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "R30_VERSION_CONFLICT"

    s3 = client.post(
        f"{BASE_URL}/{progress_id}/advance",
        headers=_auth_headers("tenant-s", role="editor"),
        json={"expected_version": 2},
    )
    assert s3.status_code == 200
    assert s3.json()["current_stage"] == "TEMPLATE_MAPPED"

    s4 = client.post(
        f"{BASE_URL}/{progress_id}/advance",
        headers=_auth_headers("tenant-s", role="editor"),
        json={"expected_version": 3},
    )
    assert s4.status_code == 200
    assert s4.json()["current_stage"] == "INTERACTIVE_READY"
    assert s4.json()["status"] == "COMPLETED"

    # Advancing past terminal stage -> 409
    terminal = client.post(
        f"{BASE_URL}/{progress_id}/advance",
        headers=_auth_headers("tenant-s", role="editor"),
        json={"expected_version": 4},
    )
    assert terminal.status_code == 409


def test_f19_patch_stream_and_delete(f19_env) -> None:
    client, _ = f19_env
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-p", role="editor", idem="idem-patch-1"),
        json={
            "deck_title": "Original Deck",
            "source_format": "markdown",
            "raw_content": SAMPLE_MARKDOWN,
        },
    )
    progress_id = created.json()["progress_id"]

    patched = client.patch(
        f"{BASE_URL}/{progress_id}",
        headers=_auth_headers("tenant-p", role="editor"),
        json={"expected_version": 1, "deck_title": "Renamed Deck", "notes": "Reviewed"},
    )
    assert patched.status_code == 200
    assert patched.json()["deck_title"] == "Renamed Deck"
    assert patched.json()["version"] == 2
    assert patched.json()["checksum_valid"] is True

    stale_patch = client.patch(
        f"{BASE_URL}/{progress_id}",
        headers=_auth_headers("tenant-p", role="editor"),
        json={"expected_version": 1, "deck_title": "Stale Update"},
    )
    assert stale_patch.status_code == 409

    stream = client.get(
        f"{BASE_URL}/{progress_id}/stream",
        headers=_auth_headers("tenant-p", role="viewer"),
    )
    assert stream.status_code == 200
    assert stream.headers.get("cache-control") == "no-store"
    assert f"event: {EVENT_TYPE}" in stream.text

    editor_del = client.delete(
        f"{BASE_URL}/{progress_id}",
        headers=_auth_headers("tenant-p", role="editor"),
    )
    assert editor_del.status_code == 403

    admin_del = client.delete(
        f"{BASE_URL}/{progress_id}",
        headers=_auth_headers("tenant-p", role="admin"),
    )
    assert admin_del.status_code == 200
    assert admin_del.json()["deleted"] is True

    after_del = client.get(
        f"{BASE_URL}/{progress_id}",
        headers=_auth_headers("tenant-p", role="viewer"),
    )
    assert after_del.status_code == 404


def test_f19_heavy_deck_triggers_progressive_island_hydration(f19_env) -> None:
    client, _ = f19_env
    heavy_md = "\n\n".join(
        f"## Slide {i} KPI Metrics\n- Poll item {i}\n- Chart metric {i}\n- Benchmark {i}"
        for i in range(1, 30)
    )
    res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-h", role="editor", idem="idem-heavy-1"),
        json={
            "deck_title": "Heavy Deck",
            "source_format": "markdown",
            "raw_content": heavy_md,
            "interactive_widgets_requested": 12,
        },
    )
    assert res.status_code == 201
    budget = res.json()["lcp_budget"]
    assert budget["eager_estimate_ms"] >= LCP_HYDRATION_BUDGET_MS
    assert budget["hydration_strategy"] == "progressive_island"
    assert budget["within_budget"] is True
