"""Comprehensive positive & negative regression tests for R30-F13 (CloudEvents & Durable Workflow Bridge)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch3.r30_f13_router import API_V2_R30_F13_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch3.r30_f13_workflow_bridge import (
    EVENT_TYPE,
    F13_CIRCUIT_BREAKER,
    F13_RATE_LIMITER,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f13_workflow_bridge import (
    RjGammaCloudeventsOutboxF13,
    RjGammaWorkflowBridgeF13,
)
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r03-cloudevents-durable-workflow-bridge"


@pytest.fixture()
def f13_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f13-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f13-auth-secret-0123456789abcdef")
    F13_RATE_LIMITER.reset()
    F13_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f13_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F13_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client, session_maker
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


def test_f13_auth_and_rbac_fail_closed(f13_env) -> None:
    client, _ = f13_env
    res = client.post(
        BASE_URL,
        json={"workflow_id": "wf_auth", "target_url": "https://hooks.example.com/wf"},
    )
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="idem-v1"),
        json={"workflow_id": "wf_auth", "target_url": "https://hooks.example.com/wf"},
    )
    assert viewer_res.status_code == 403
    assert viewer_res.headers.get("cache-control") == "no-store"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://hooks.example.com/insecure",
        "https://localhost/internal",
        "https://127.0.0.1/admin",
        "https://[::1]/loopback",
        "https://10.0.0.5/private",
        "https://192.168.1.10/private",
        "https://172.16.0.1/private",
        "https://169.254.169.254/latest/meta-data/",
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://user:pass@hooks.example.com/wf",
    ],
)
def test_f13_ssrf_url_validation_rejects_with_422(f13_env, bad_url: str) -> None:
    client, _ = f13_env
    res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem=f"idem-ssrf-{abs(hash(bad_url))}"),
        json={"workflow_id": "wf_ssrf", "target_url": bad_url},
    )
    assert res.status_code == 422
    assert res.json()["code"] == "R30_SSRF_URL_REJECTED"


def test_f13_enqueue_sla_idempotency_and_hmac_seal(f13_env) -> None:
    client, _ = f13_env
    missing_idem = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"workflow_id": "wf_1", "target_url": "https://hooks.example.com/wf"},
    )
    assert missing_idem.status_code == 400

    payload = {
        "workflow_id": "wf_deck_export",
        "target_url": "https://hooks.example.com/cloudevents",
        "event_data": {"deck_id": "deck_42", "format": "pptx"},
        "max_attempts": 3,
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f13-001")

    t0 = time.perf_counter()
    created = client.post(BASE_URL, headers=headers, json=payload)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert created.status_code == 201
    assert elapsed_ms < 500.0

    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "PENDING"
    assert body["checksum_valid"] is True
    assert body["sla_within_50ms_enqueue"] is True
    assert body["enqueue_overhead_ms"] < 50.0
    assert body["cloudevent"]["specversion"] == "1.0"
    assert body["cloudevent"]["type"] == EVENT_TYPE

    replay = client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"
    assert replay.json()["resource_id"] == body["resource_id"]

    conflict = client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "workflow_id": "wf_different"},
    )
    assert conflict.status_code == 409


def test_f13_outbox_poll_retry_backoff_and_dlq_promotion(f13_env) -> None:
    client, _ = f13_env
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-dlq-001"),
        json={
            "workflow_id": "wf_retry",
            "target_url": "https://hooks.example.com/retry",
            "max_attempts": 2,
            "base_backoff_seconds": 1.0,
        },
    )
    assert created.status_code == 201
    outbox_id = created.json()["resource_id"]

    attempt_1 = client.post(
        f"{BASE_URL}/{outbox_id}/poll",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"simulate_failure": True, "failure_reason": "timeout"},
    )
    assert attempt_1.status_code == 200
    b1 = attempt_1.json()
    assert b1["status"] == "RETRY_SCHEDULED"
    assert b1["attempt_count"] == 1
    assert b1["next_retry_at"] is not None
    assert b1["dlq_reason"] is None
    assert b1["checksum_valid"] is True

    attempt_2 = client.post(
        f"{BASE_URL}/{outbox_id}/poll",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"simulate_failure": True, "failure_reason": "503_unavailable"},
    )
    assert attempt_2.status_code == 200
    b2 = attempt_2.json()
    assert b2["status"] == "DLQ"
    assert b2["attempt_count"] == 2
    assert "max_attempts_exceeded(2/2)" in b2["dlq_reason"]
    assert b2["checksum_valid"] is True

    terminal = client.post(
        f"{BASE_URL}/{outbox_id}/poll",
        headers=_auth_headers("tenant-a", role="editor"),
        json={},
    )
    assert terminal.status_code == 409


def test_f13_idor_optimistic_lock_sse_and_cascading_delete(f13_env) -> None:
    client, session_maker = f13_env
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-lifecycle"),
        json={
            "workflow_id": "wf_lifecycle",
            "target_url": "https://hooks.example.com/lifecycle",
        },
    )
    assert created.status_code == 201
    outbox_id = created.json()["resource_id"]

    # Cross-tenant IDOR protection
    assert client.get(f"{BASE_URL}/{outbox_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code == 404
    listing_b = client.get(BASE_URL, headers=_auth_headers("tenant-b", role="viewer"))
    assert listing_b.status_code == 200
    assert listing_b.json()["total"] == 0

    # Optimistic locking 409
    stale_patch = client.patch(
        f"{BASE_URL}/{outbox_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 99, "reviewer_note": "stale"},
    )
    assert stale_patch.status_code == 409

    ok_patch = client.patch(
        f"{BASE_URL}/{outbox_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "reviewer_note": "approved"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 2
    assert ok_patch.json()["checksum_valid"] is True

    # Poll to deliver
    delivered = client.post(
        f"{BASE_URL}/{outbox_id}/poll",
        headers=_auth_headers("tenant-a", role="editor"),
        json={},
    )
    assert delivered.status_code == 200
    assert delivered.json()["status"] == "DELIVERED"
    assert delivered.json()["delivery_count"] == 2

    # SSE stream
    sse = client.get(f"{BASE_URL}/{outbox_id}/stream", headers=_auth_headers("tenant-a", role="viewer"))
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert EVENT_TYPE in sse.text

    # RBAC on delete (editor forbidden, admin allowed)
    assert client.delete(f"{BASE_URL}/{outbox_id}", headers=_auth_headers("tenant-a", role="editor")).status_code == 403
    deleted = client.delete(f"{BASE_URL}/{outbox_id}", headers=_auth_headers("tenant-a", role="admin"))
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert deleted.json()["deleted_bridges_count"] == 2

    async def _verify_cascaded() -> tuple[int, int]:
        async with session_maker() as session:
            parents = list(
                (await session.execute(select(RjGammaCloudeventsOutboxF13).where(RjGammaCloudeventsOutboxF13.id == outbox_id))).scalars().all()
            )
            children = list(
                (await session.execute(select(RjGammaWorkflowBridgeF13).where(RjGammaWorkflowBridgeF13.outbox_id == outbox_id))).scalars().all()
            )
            return len(parents), len(children)

    assert asyncio.run(_verify_cascaded()) == (0, 0)


def test_f13_degraded_fallback_and_rate_limit(f13_env) -> None:
    client, _ = f13_env
    res = client.post(
        BASE_URL,
        headers={
            **_auth_headers("tenant-a", role="editor", idem="idem-degraded"),
            "X-Simulate-Degradation": "true",
        },
        json={"workflow_id": "wf_degraded", "target_url": "https://hooks.example.com/degraded"},
    )
    assert res.status_code == 201
    assert res.json()["status"] == "DEGRADED_BUFFERED"
    assert res.json()["degraded_buffered"] is True

    F13_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={"workflow_id": "wf_rl", "target_url": "https://hooks.example.com/rl"},
    )
    assert rl_res.status_code == 429
    assert int(rl_res.headers["retry-after"]) >= 1
