"""Comprehensive positive & negative regression tests for R30-F10 (Unified AI Router & DLP Guardrails)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch2.r30_f10_router import API_V2_R30_F10_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch2.r30_f10_ai_router import (
    EVENT_TYPE,
    F10_RATE_LIMITER,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f10_ai_router import (  # noqa: F401
    RjGammaAiDlpUsageLedgerF10,
    RjGammaAiRoutingTraceF10,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r38-unified-ai-router-dlp-guardrails"


@pytest.fixture()
def f10_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f10-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f10-auth-secret-0123456789abcdef")
    F10_RATE_LIMITER.reset()

    db_path = tmp_path / "f10_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F10_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(actor_id=f"usr_{tenant_id}_{role}", tenant_id=tenant_id, roles=[role])
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f10_auth_and_rbac_fail_closed(f10_client: TestClient) -> None:
    res = f10_client.post(BASE_URL, json={"prompt": "Hello world"})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer_res = f10_client.post(BASE_URL, headers=_auth_headers("tenant-a", role="viewer", idem="idem-v1"), json={"prompt": "Hello world"})
    assert viewer_res.status_code == 403


def test_f10_pareto_routing_dlp_redaction_and_idempotency(f10_client: TestClient) -> None:
    missing_idem = f10_client.post(BASE_URL, headers=_auth_headers("tenant-a", role="editor"), json={"prompt": "Draft executive slide"})
    assert missing_idem.status_code == 400

    payload = {
        "prompt": "Send deck to alice@example.com with SSN 123-45-6789 and key AKIAIOSFODNN7EXAMPLE",
        "task_profile": "low_cost",
        "data_residency": "us",
        "dlp_action": "redact",
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f10-001")
    created = f10_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["checksum_valid"] is True
    assert body["dlp_findings_count"] == 3
    assert "alice@example.com" not in body["dlp"]["sanitized_prompt_preview"]
    assert body["routing"]["router_overhead_ms"] < 10.0
    assert body["cloudevent"]["type"] == EVENT_TYPE

    replay = f10_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f10_client.post(BASE_URL, headers=headers, json={**payload, "prompt": "Different prompt"})
    assert conflict.status_code == 409


def test_f10_dlp_block_mode_rejects_pii(f10_client: TestClient) -> None:
    res = f10_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-dlp-block"),
        json={"prompt": "Email ceo@acme.org right now", "dlp_action": "block"},
    )
    assert res.status_code == 422
    assert res.json()["code"] == "R30_DLP_POLICY_BLOCKED"


def test_f10_idor_optimistic_lock_sse_and_immutable_ledger(f10_client: TestClient) -> None:
    created = f10_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-lifecycle"),
        json={"prompt": "Build architecture overview slide", "task_profile": "max_quality"},
    )
    assert created.status_code == 201
    trace_id = created.json()["resource_id"]

    assert f10_client.get(f"{BASE_URL}/{trace_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code == 404
    assert f10_client.patch(f"{BASE_URL}/{trace_id}", headers=_auth_headers("tenant-a", role="editor"), json={"expected_version": 99, "status": "ESCALATED"}).status_code == 409

    ok_patch = f10_client.patch(f"{BASE_URL}/{trace_id}", headers=_auth_headers("tenant-a", role="editor"), json={"expected_version": 1, "status": "COMPLETED", "reviewer_note": "Verified"})
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 2
    assert ok_patch.json()["checksum_valid"] is True

    sse = f10_client.get(f"{BASE_URL}/{trace_id}/stream", headers=_auth_headers("tenant-a", role="viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    assert f10_client.delete(f"{BASE_URL}/{trace_id}", headers=_auth_headers("tenant-a", role="editor")).status_code == 403
    admin_del = f10_client.delete(f"{BASE_URL}/{trace_id}", headers=_auth_headers("tenant-a", role="admin"))
    assert admin_del.status_code == 200
    assert admin_del.json()["usage_ledger_preserved"] is True

    usage = f10_client.get(f"{BASE_URL}/usage", headers=_auth_headers("tenant-a", role="viewer"))
    assert usage.status_code == 200
    assert usage.json()["total_routed_requests"] == 1


def test_f10_degraded_fallback_under_500ms_and_rate_limit(f10_client: TestClient) -> None:
    t0 = time.perf_counter()
    res = f10_client.post(
        BASE_URL,
        headers={**_auth_headers("tenant-a", role="editor", idem="idem-degraded"), "X-Simulate-Pool-Degradation": "true"},
        json={"prompt": "Fallback test prompt"},
    )
    assert res.status_code == 201
    assert (time.perf_counter() - t0) * 1000.0 < 500.0
    assert res.json()["status"] == "FALLBACK_LOCAL"

    F10_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl_res = f10_client.post(BASE_URL, headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"), json={"prompt": "Rate limited"})
    assert rl_res.status_code == 429
    assert int(rl_res.headers["retry-after"]) >= 1
