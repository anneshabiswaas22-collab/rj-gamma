"""Comprehensive positive & negative regression tests for R30-F21 (Edge Caching, Streaming & Latency Optimization)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch5.r30_f21_router import API_V2_R30_F21_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch5.r30_f21_edge_cache import (
    EVENT_TYPE,
    F21_CIRCUIT_BREAKER,
    F21_RATE_LIMITER,
    SCHEMA_VERSION,
    build_cache_control_header,
    compute_cache_key,
    compute_strong_etag,
    evaluate_edge_latency_sla,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f21_edge_cache import (  # noqa: F401
    RjGammaEdgeCacheMetricF21,
    RjGammaEdgeCachePolicyF21,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/edge-caching-streaming-latency-optimization"


@pytest.fixture()
def f21_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f21-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f21-auth-secret-0123456789abcdef")
    F21_RATE_LIMITER.reset()
    F21_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f21_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F21_ROUTER, prefix="/api/v2")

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


def test_f21_core_algorithm_helpers() -> None:
    key_a = compute_cache_key(
        tenant_id="tenant-a",
        origin_path="api/v2/decks/public",
        vary_headers=["Accept-Encoding", "Accept-Language"],
    )
    key_b = compute_cache_key(
        tenant_id="tenant-a",
        origin_path="/api/v2/decks/public",
        vary_headers=["accept-language", "accept-encoding"],
    )
    assert len(key_a) == 64
    assert key_a == key_b

    digest, etag = compute_strong_etag({"hello": "edge"})
    assert len(digest) == 64
    assert etag == f'"{digest}"'

    cc = build_cache_control_header(60, 300, public_cache=True)
    assert cc == "public, max-age=60, s-maxage=60, stale-while-revalidate=300"

    assert evaluate_edge_latency_sla(39.9) is True
    assert evaluate_edge_latency_sla(40.0) is False


def test_f21_auth_rbac_and_missing_idempotency(f21_client: TestClient) -> None:
    res = f21_client.post(BASE_URL, json={"origin_path": "/decks/1"})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer = f21_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="i1"),
        json={"origin_path": "/decks/1"},
    )
    assert viewer.status_code == 403

    missing_idem = f21_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"origin_path": "/decks/1"},
    )
    assert missing_idem.status_code == 400


def test_f21_idempotency_purge_lifecycle_idor_sse_and_rate_limit(f21_client: TestClient) -> None:
    payload = {
        "origin_path": "/api/v2/decks/public",
        "ttl_seconds": 60,
        "swr_seconds": 300,
        "surrogate_keys": ["decks-public", "tenant-a-assets"],
        "streaming_enabled": True,
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f21-001")

    created = f21_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["checksum_valid"] is True
    assert body["edge_sla_ok"] is True
    assert body["cache_control"] == "public, max-age=60, s-maxage=60, stale-while-revalidate=300"
    assert body["etag"].startswith('"') and body["etag"].endswith('"')
    policy_id = body["policy_id"]

    replay = f21_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f21_client.post(BASE_URL, headers=headers, json={**payload, "ttl_seconds": 120})
    assert conflict.status_code == 409

    listed = f21_client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    assert (
        f21_client.get(f"{BASE_URL}/{policy_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code
        == 404
    )

    fetched = f21_client.get(f"{BASE_URL}/{policy_id}", headers=_auth_headers("tenant-a", role="viewer"))
    assert fetched.status_code == 200
    assert fetched.headers.get("etag") == body["etag"]

    assert (
        f21_client.patch(
            f"{BASE_URL}/{policy_id}",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 99, "ttl_seconds": 120},
        ).status_code
        == 409
    )

    patched = f21_client.patch(
        f"{BASE_URL}/{policy_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "ttl_seconds": 120},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["ttl_seconds"] == 120
    assert patched.json()["checksum_valid"] is True

    purged = f21_client.post(
        f"{BASE_URL}/{policy_id}/purge",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"surrogate_keys": ["decks-public"], "reason": "content_updated"},
    )
    assert purged.status_code == 200
    assert purged.json()["status"] == "PURGED"
    assert purged.json()["purged_count"] == 1
    assert purged.json()["edge_sla_ok"] is True

    sse = f21_client.get(
        f"{BASE_URL}/{policy_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    assert (
        f21_client.delete(f"{BASE_URL}/{policy_id}", headers=_auth_headers("tenant-a", role="editor")).status_code
        == 403
    )
    deleted = f21_client.delete(
        f"{BASE_URL}/{policy_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.json()["metrics_preserved"] is True
    assert deleted.json()["metric_count"] == 2

    F21_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f21_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={"origin_path": "/decks/rl"},
    )
    assert rl.status_code == 429
