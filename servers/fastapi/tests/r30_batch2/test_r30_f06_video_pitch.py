"""Positive and negative regression tests for R30-F06 (R02 Narrated Async Video Pitch Export)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from api.v2.r30_batch2.r30_f06_router import _F06_SERVICE, API_V2_R30_F06_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch2.r30_f06_video_pitch import (
    EVENT_TYPE,
    GENESIS_CHECKSUM,
    SCHEMA_VERSION,
    verify_export_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f06_video_pitch import RjGammaCoreF06Segment, RjGammaCoreF06State
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlmodel import SQLModel

BASE = "/api/v2/rj_gamma/r02-narrated-async-video-pitch-export"


def _make_client(tmp_path: Path) -> tuple[TestClient, AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f06.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F06_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override
    return TestClient(app), engine, maker


def _valid_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "deck_id": "deck-series-b-2026",
        "pitch_title": "Series B Narrated Walkthrough",
        "voice_profile": "executive_warm",
        "resolution": "1080p",
        "fps": 30,
        "rrf_k": 60,
        "max_segments": 5,
        "predicates": {
            "required_tags": ["investor"],
            "excluded_tags": ["internal-draft"],
            "min_duration_ms": 4000,
            "max_duration_ms": 60000,
            "audience": "vc",
        },
        "segments": [
            {
                "title": "Internal Scratchpad",
                "script_text": "Should be excluded by tag_not_in predicate.",
                "duration_ms": 12000,
                "tags": ["investor", "internal-draft"],
                "semantic_score": 0.99,
                "lexical_score": 0.99,
                "engagement_weight": 0.99,
                "audience": "vc",
            },
            {
                "title": "Traction & ARR Velocity",
                "script_text": "Net dollar retention reached 134 percent across enterprise cohorts.",
                "duration_ms": 15000,
                "tags": ["investor", "metrics"],
                "semantic_score": 0.96,
                "lexical_score": 0.92,
                "engagement_weight": 0.95,
                "audience": "vc",
            },
            {
                "title": "Market Expansion Thesis",
                "script_text": "Expanding into EMEA and APAC with self-serve video pitch workflows.",
                "duration_ms": 18000,
                "tags": ["investor", "strategy"],
                "semantic_score": 0.72,
                "lexical_score": 0.68,
                "engagement_weight": 0.74,
                "audience": "vc",
            },
            {
                "title": "Too Short Teaser",
                "script_text": "Filtered out by min_duration_ms.",
                "duration_ms": 1500,
                "tags": ["investor"],
                "semantic_score": 0.98,
                "lexical_score": 0.98,
                "engagement_weight": 0.98,
                "audience": "vc",
            },
        ],
        "target_status": "READY",
    }
    base.update(overrides)
    return base


def test_f06_positive_rrf_bitmap_hmac_idempotency_sse_patch_and_cascade_delete(tmp_path: Path) -> None:
    client, engine, maker = _make_client(tmp_path)
    _F06_SERVICE.reset_tenant_controls()
    try:
        tok_admin = issue_signed_bearer_token(
            actor_id="admin-1",
            tenant_id="tenant-alpha",
            roles=["admin"],
        )
        hdrs = {"Authorization": f"Bearer {tok_admin}", "Idempotency-Key": "idem-f06-001"}

        # 201 Created
        r1 = client.post(BASE, json=_valid_payload(), headers=hdrs)
        assert r1.status_code == 201, r1.text
        assert r1.headers.get("X-Idempotent-Replayed") == "false"
        body = r1.json()
        assert body["schema_version"] == SCHEMA_VERSION
        assert body["status"] == "READY"
        assert body["version"] == 1
        assert body["degraded_fallback_used"] is False

        # Verify R22 bitmap pre-filter + predicate pushdown + RRF ordering
        plan = body["query_plan"]
        assert plan["pushdown_applied"] is True
        assert plan["candidate_count"] == 4
        assert plan["filtered_count"] == 2
        assert plan["selected_count"] == 2
        assert plan["strategy"] == "BITMAP_PUSHDOWN_RRF_SCAN"
        titles = [seg["title"] for seg in body["segments"]]
        assert titles == ["Traction & ARR Velocity", "Market Expansion Thesis"]
        assert body["segments"][0]["rrf_score"] > body["segments"][1]["rrf_score"]

        # Verify HMAC-SHA256 audit checksum & tamper detection
        assert verify_export_hmac_checksum(
            expected_checksum=body["audit_checksum"],
            previous_checksum=GENESIS_CHECKSUM,
            tenant_id="tenant-alpha",
            idempotency_key="idem-f06-001",
            status="READY",
            version=1,
            payload=body["payload"],
        )
        assert not verify_export_hmac_checksum(
            expected_checksum="0" * 64,
            previous_checksum=GENESIS_CHECKSUM,
            tenant_id="tenant-alpha",
            idempotency_key="idem-f06-001",
            status="READY",
            version=1,
            payload=body["payload"],
        )

        # 200 Idempotent Replay
        r2 = client.post(BASE, json=_valid_payload(), headers=hdrs)
        assert r2.status_code == 200
        assert r2.headers.get("X-Idempotent-Replayed") == "true"
        assert r2.json()["export_id"] == body["export_id"]

        # 409 Idempotency Conflict (same key, different payload)
        r_conflict = client.post(
            BASE,
            json=_valid_payload(pitch_title="Mutated Payload Title"),
            headers=hdrs,
        )
        assert r_conflict.status_code == 409
        assert r_conflict.headers.get("Cache-Control") == "no-store"
        assert r_conflict.json()["code"] == "R30_IDEMPOTENCY_CONFLICT"

        # GET list and GET by id
        export_id = body["export_id"]
        r_list = client.get(BASE, headers={"Authorization": f"Bearer {tok_admin}"})
        assert r_list.status_code == 200
        assert r_list.json()["count"] == 1

        r_get = client.get(f"{BASE}/{export_id}", headers={"Authorization": f"Bearer {tok_admin}"})
        assert r_get.status_code == 200
        assert r_get.json()["export_id"] == export_id

        # Optimistic lock PATCH -> v2
        r_patch = client.patch(
            f"{BASE}/{export_id}",
            json={
                "expected_version": 1,
                "status": "PUBLISHED",
                "pitch_title": "Series B Final Narrated Cut",
            },
            headers={"Authorization": f"Bearer {tok_admin}"},
        )
        assert r_patch.status_code == 200, r_patch.text
        patched = r_patch.json()
        assert patched["version"] == 2
        assert patched["status"] == "PUBLISHED"
        assert patched["pitch_title"] == "Series B Final Narrated Cut"
        assert verify_export_hmac_checksum(
            expected_checksum=patched["audit_checksum"],
            previous_checksum=body["audit_checksum"],
            tenant_id="tenant-alpha",
            idempotency_key="idem-f06-001",
            status="PUBLISHED",
            version=2,
            payload=patched["payload"],
        )

        # Stale expected_version -> 409
        r_stale = client.patch(
            f"{BASE}/{export_id}",
            json={"expected_version": 1, "status": "READY"},
            headers={"Authorization": f"Bearer {tok_admin}"},
        )
        assert r_stale.status_code == 409
        assert r_stale.headers.get("Cache-Control") == "no-store"
        assert r_stale.json()["code"] == "R30_VERSION_CONFLICT"

        # SSE stream emits CloudEvents for state and narrated segments
        r_sse = client.get(
            f"{BASE}/{export_id}/stream",
            headers={"Authorization": f"Bearer {tok_admin}"},
        )
        assert r_sse.status_code == 200
        assert "text/event-stream" in r_sse.headers.get("content-type", "")
        assert EVENT_TYPE in r_sse.text
        assert "Traction & ARR Velocity" in r_sse.text

        # Cascading delete removes parent state and child segment rows
        r_del = client.delete(
            f"{BASE}/{export_id}",
            headers={"Authorization": f"Bearer {tok_admin}"},
        )
        assert r_del.status_code == 200
        assert r_del.json()["deleted"] is True
        assert r_del.json()["deleted_segments"] == 2

        assert (
            client.get(f"{BASE}/{export_id}", headers={"Authorization": f"Bearer {tok_admin}"}).status_code
            == 404
        )

        async def _count_remaining() -> tuple[int, int]:
            async with maker() as session:
                states = (await session.execute(select(RjGammaCoreF06State))).scalars().all()
                segs = (await session.execute(select(RjGammaCoreF06Segment))).scalars().all()
                return len(states), len(segs)

        assert asyncio.run(_count_remaining()) == (0, 0)
    finally:
        asyncio.run(engine.dispose())


def test_f06_negative_auth_idor_validation_and_degraded_fallback(tmp_path: Path) -> None:
    client, engine, _maker = _make_client(tmp_path)
    _F06_SERVICE.reset_tenant_controls()
    try:
        # 401 on missing credentials or spoofed headers
        r_unauth = client.get(
            BASE,
            headers={"x-tenant-id": "tenant-a", "x-actor-roles": "admin"},
        )
        assert r_unauth.status_code == 401
        assert r_unauth.headers.get("Cache-Control") == "no-store"

        tok_a_viewer = issue_signed_bearer_token(
            actor_id="viewer-a",
            tenant_id="tenant-a",
            roles=["viewer"],
        )
        tok_a_editor = issue_signed_bearer_token(
            actor_id="editor-a",
            tenant_id="tenant-a",
            roles=["editor"],
        )
        tok_a_admin = issue_signed_bearer_token(
            actor_id="admin-a",
            tenant_id="tenant-a",
            roles=["admin"],
        )
        tok_b_admin = issue_signed_bearer_token(
            actor_id="admin-b",
            tenant_id="tenant-b",
            roles=["admin"],
        )

        # 403 viewer write downgrade & header tenant mismatch
        r_viewer_write = client.post(
            BASE,
            json=_valid_payload(),
            headers={"Authorization": f"Bearer {tok_a_viewer}", "Idempotency-Key": "k-v1"},
        )
        assert r_viewer_write.status_code == 403
        assert r_viewer_write.headers.get("Cache-Control") == "no-store"

        r_mismatch = client.get(
            BASE,
            headers={"Authorization": f"Bearer {tok_a_admin}", "x-tenant-id": "tenant-b"},
        )
        assert r_mismatch.status_code == 403

        # 400 missing Idempotency-Key
        r_no_idem = client.post(
            BASE,
            json=_valid_payload(),
            headers={"Authorization": f"Bearer {tok_a_editor}"},
        )
        assert r_no_idem.status_code == 400
        assert r_no_idem.headers.get("Cache-Control") == "no-store"
        assert r_no_idem.json()["code"] == "R30_MISSING_IDEMPOTENCY_KEY"

        # 400 predicates filtering out all segments
        r_empty_filter = client.post(
            BASE,
            json=_valid_payload(predicates={"required_tags": ["nonexistent-tag"]}),
            headers={"Authorization": f"Bearer {tok_a_editor}", "Idempotency-Key": "k-empty"},
        )
        assert r_empty_filter.status_code == 400
        assert r_empty_filter.json()["code"] == "R30_NO_MATCHING_SEGMENTS"

        # 422 validation error with no URL/context leakage
        r_invalid = client.post(
            BASE,
            json={"deck_id": "d1", "unknown_extra_field": True},
            headers={"Authorization": f"Bearer {tok_a_editor}", "Idempotency-Key": "k-422"},
        )
        assert r_invalid.status_code == 422
        assert r_invalid.headers.get("Cache-Control") == "no-store"
        err_items = r_invalid.json()["details"]["errors"]
        assert all("url" not in item and "ctx" not in item for item in err_items)

        # Per-tenant degraded fallback (<500ms) isolated from tenant B
        _F06_SERVICE.set_tenant_degraded("tenant-a", True)
        try:
            t0 = time.perf_counter()
            r_deg_a = client.post(
                BASE,
                json=_valid_payload(),
                headers={"Authorization": f"Bearer {tok_a_editor}", "Idempotency-Key": "k-deg-a"},
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert r_deg_a.status_code == 201
            assert elapsed_ms < 500.0
            assert r_deg_a.json()["status"] == "DEGRADED_FALLBACK"
            assert r_deg_a.json()["degraded_fallback_used"] is True
            assert r_deg_a.json()["query_plan"]["strategy"] == "DEGRADED_BITMAP_FAST_PATH"

            r_norm_b = client.post(
                BASE,
                json=_valid_payload(),
                headers={"Authorization": f"Bearer {tok_b_admin}", "Idempotency-Key": "k-norm-b"},
            )
            assert r_norm_b.status_code == 201
            assert r_norm_b.json()["status"] == "READY"
            assert r_norm_b.json()["degraded_fallback_used"] is False
        finally:
            _F06_SERVICE.set_tenant_degraded("tenant-a", False)

        export_id_a = r_deg_a.json()["export_id"]

        # 403 editor cannot delete (admin required)
        r_ed_del = client.delete(
            f"{BASE}/{export_id_a}",
            headers={"Authorization": f"Bearer {tok_a_editor}"},
        )
        assert r_ed_del.status_code == 403

        # Cross-tenant IDOR blocked (404) across GET, PATCH, SSE, DELETE
        assert (
            client.get(
                f"{BASE}/{export_id_a}",
                headers={"Authorization": f"Bearer {tok_b_admin}"},
            ).status_code
            == 404
        )
        assert (
            client.patch(
                f"{BASE}/{export_id_a}",
                json={"expected_version": 1, "status": "PUBLISHED"},
                headers={"Authorization": f"Bearer {tok_b_admin}"},
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"{BASE}/{export_id_a}/stream",
                headers={"Authorization": f"Bearer {tok_b_admin}"},
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"{BASE}/{export_id_a}",
                headers={"Authorization": f"Bearer {tok_b_admin}"},
            ).status_code
            == 404
        )

        # Circuit breaker trips after 5 failures for tenant-a only
        for _ in range(5):
            _F06_SERVICE.record_tenant_failure("tenant-a")
        assert _F06_SERVICE.is_tenant_degraded("tenant-a") is True
        assert _F06_SERVICE.is_tenant_degraded("tenant-b") is False
    finally:
        _F06_SERVICE.reset_tenant_controls()
        asyncio.run(engine.dispose())
