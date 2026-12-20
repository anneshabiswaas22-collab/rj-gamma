"""Comprehensive positive & negative regression tests for R30-F11 (Telemetry, Error & Usage Metering Hook)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch3.r30_f11_router import API_V2_R30_F11_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch3.r30_f11_telemetry import (
    EVENT_TYPE,
    F11_RATE_LIMITER,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f11_telemetry import (
    RjGammaTelemetrySloWindowF11,
    RjGammaTelemetrySpanF11,
)
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r07-telemetry-error-usage-metering-hook"


@pytest.fixture()
def f11_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f11-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f11-auth-secret-0123456789abcdef")
    F11_RATE_LIMITER.reset()

    db_path = tmp_path / "f11_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F11_ROUTER, prefix="/api/v2")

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
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def _sample_payload() -> dict:
    normal_spans = [
        {
            "trace_id": f"trace-normal-{i:03d}",
            "service_name": "slide-renderer",
            "latency_ms": 80.0 + i,
            "status_code": 200,
            "cost_usd": 0.001,
        }
        for i in range(40)
    ]
    critical_spans = [
        {
            "trace_id": "trace-err-500",
            "service_name": "llm-gateway",
            "latency_ms": 120.0,
            "status_code": 500,
            "cost_usd": 0.002,
        },
        {
            "trace_id": "trace-err-flag",
            "service_name": "template-engine",
            "latency_ms": 95.0,
            "status_code": 200,
            "cost_usd": 0.001,
            "error": True,
        },
        {
            "trace_id": "trace-slow-slo",
            "service_name": "pptx-exporter",
            "latency_ms": 900.0,
            "status_code": 200,
            "cost_usd": 0.003,
        },
        {
            "trace_id": "trace-cost-anomaly",
            "service_name": "video-synthesizer",
            "latency_ms": 220.0,
            "status_code": 200,
            "cost_usd": 0.25,
        },
    ]
    return {
        "window_label": "prod-5m-window",
        "head_sample_rate": 0.0,
        "latency_slo_ms": 500.0,
        "cost_anomaly_usd": 0.05,
        "spans": normal_spans + critical_spans,
    }


def test_f11_auth_rbac_and_missing_idempotency(f11_env) -> None:
    client, _ = f11_env
    payload = _sample_payload()

    unauth = client.post(BASE_URL, json=payload)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    forbidden = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="idem-v1"),
        json=payload,
    )
    assert forbidden.status_code == 403

    missing_idem = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json=payload,
    )
    assert missing_idem.status_code == 400
    assert missing_idem.json()["code"] == "R30_MISSING_IDEMPOTENCY_KEY"


def test_f11_adaptive_sampling_100pct_critical_retention_and_idempotency(f11_env) -> None:
    client, _ = f11_env
    payload = _sample_payload()
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f11-001")

    created = client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers["x-idempotent-replayed"] == "false"
    assert created.headers["cache-control"] == "no-store"

    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ALERTING"
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == EVENT_TYPE

    metrics = body["metrics"]
    assert metrics["hash_algorithm"] == "SHA-256"
    assert metrics["error_traces_total"] == 2
    assert metrics["error_traces_retained_pct"] == 100.0
    assert metrics["high_latency_traces_total"] == 1
    assert metrics["high_latency_retained_pct"] == 100.0
    assert metrics["cost_anomaly_traces_total"] == 1
    assert metrics["cost_anomaly_retained_pct"] == 100.0
    assert metrics["sampled_spans"] == 4
    assert metrics["instrumentation_overhead_ms"] < 10.0
    assert metrics["instrumentation_overhead_pct"] < 1.5
    assert metrics["overhead_within_sla"] is True

    sampled_ids = {s["trace_id"] for s in body["spans"]}
    assert sampled_ids == {
        "trace-err-500",
        "trace-err-flag",
        "trace-slow-slo",
        "trace-cost-anomaly",
    }

    replay = client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"
    assert replay.json()["resource_id"] == body["resource_id"]

    conflict = client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "window_label": "different-label"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "R30_IDEMPOTENCY_CONFLICT"


def test_f11_lifecycle_idor_optimistic_lock_sse_and_cascade_delete(f11_env) -> None:
    client, session_maker = f11_env
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-life-001"),
        json=_sample_payload(),
    )
    assert created.status_code == 201
    window_id = created.json()["resource_id"]

    listed = client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    # Cross-tenant IDOR must return 404
    assert (
        client.get(
            f"{BASE_URL}/{window_id}",
            headers=_auth_headers("tenant-b", role="viewer"),
        ).status_code
        == 404
    )

    # Stale optimistic lock version must return 409
    stale = client.patch(
        f"{BASE_URL}/{window_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 99, "status": "RESOLVED"},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "R30_VERSION_CONFLICT"

    # Valid patch increments version and preserves HMAC seal
    patched = client.patch(
        f"{BASE_URL}/{window_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "status": "RESOLVED", "reviewer_note": "Triaged"},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["status"] == "RESOLVED"
    assert patched.json()["checksum_valid"] is True

    # SSE stream emits CloudEvent
    sse = client.get(
        f"{BASE_URL}/{window_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text
    assert sse.headers.get("cache-control") == "no-store"

    # Editor cannot delete (403); admin cascades child spans
    assert (
        client.delete(
            f"{BASE_URL}/{window_id}",
            headers=_auth_headers("tenant-a", role="editor"),
        ).status_code
        == 403
    )
    deleted = client.delete(
        f"{BASE_URL}/{window_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert deleted.json()["deleted_spans_count"] == 4

    async def _verify_cascaded() -> tuple[int, int]:
        async with session_maker() as session:
            win_rows = list(
                (
                    await session.execute(
                        select(RjGammaTelemetrySloWindowF11).where(
                            RjGammaTelemetrySloWindowF11.id == window_id
                        )
                    )
                ).scalars()
            )
            span_rows = list(
                (
                    await session.execute(
                        select(RjGammaTelemetrySpanF11).where(
                            RjGammaTelemetrySpanF11.window_id == window_id
                        )
                    )
                ).scalars()
            )
            return len(win_rows), len(span_rows)

    assert asyncio.run(_verify_cascaded()) == (0, 0)


def test_f11_degraded_fallback_and_rate_limit(f11_env) -> None:
    client, _ = f11_env
    payload = {**_sample_payload(), "head_sample_rate": 1.0}

    t0 = time.perf_counter()
    degraded = client.post(
        BASE_URL,
        headers={
            **_auth_headers("tenant-a", role="editor", idem="idem-degraded"),
            "X-Simulate-Collector-Degradation": "true",
        },
        json=payload,
    )
    assert degraded.status_code == 201
    assert (time.perf_counter() - t0) * 1000.0 < 500.0
    body = degraded.json()
    assert body["status"] == "DEGRADED_BUFFER"
    assert body["metrics"]["degraded_fallback"] is True
    # Even when degraded, 100% of critical traces are retained while normal spans are shed
    assert body["metrics"]["sampled_spans"] == 4

    F11_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json=payload,
    )
    assert rl_res.status_code == 429
    assert int(rl_res.headers["retry-after"]) >= 1
