"""Comprehensive positive & negative regression tests for R30-F25 (R16 Feature Flags & Controlled Rollout SDK)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch5.r30_f25_router import API_V2_R30_F25_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch5.r30_f25_feature_flags import (
    EVENT_TYPE,
    F25_RATE_LIMITER,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f25_feature_flags import (  # noqa: F401
    RjGammaFeatureFlagF25,
    RjGammaFlagEvaluationF25,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r16-feature-flags-controlled-rollout-sdk"


@pytest.fixture()
def f25_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f25-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f25-auth-secret-0123456789abcdef")
    F25_RATE_LIMITER.reset()

    db_path = tmp_path / "f25_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F25_ROUTER, prefix="/api/v2")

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


def test_f25_consistent_hashing_kill_switch_and_lifecycle(f25_client: TestClient) -> None:
    assert f25_client.post(BASE_URL, json={"flag_key": "ai.deck_v2"}).status_code == 401
    assert f25_client.post(BASE_URL, headers=_auth_headers("tenant-a", role="viewer", idem="v1"), json={"flag_key": "ai.deck_v2"}).status_code == 403

    payload = {
        "flag_key": "ai.deck_v2",
        "rollout_percentage": 50,
        "allowlist_subjects": ["user:vip"],
        "denylist_subjects": ["user:blocked"],
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f25-001")
    created = f25_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["checksum_valid"] is True
    flag_id = body["flag_id"]

    replay = f25_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"
    assert f25_client.post(BASE_URL, headers=headers, json={**payload, "rollout_percentage": 80}).status_code == 409

    vip = f25_client.post(f"{BASE_URL}/{flag_id}/evaluate", headers=_auth_headers("tenant-a", role="viewer"), json={"subject_key": "user:vip"})
    assert vip.status_code == 200
    assert vip.json()["enabled"] is True
    assert vip.json()["reason"] == "ALLOWLIST"
    assert vip.json()["sla_under_5ms"] is True

    blocked = f25_client.post(f"{BASE_URL}/{flag_id}/evaluate", headers=_auth_headers("tenant-a", role="viewer"), json={"subject_key": "user:blocked"})
    assert blocked.status_code == 200
    assert blocked.json()["enabled"] is False
    assert blocked.json()["reason"] == "DENYLIST"

    # Consistent bucketing check
    e1 = f25_client.post(f"{BASE_URL}/{flag_id}/evaluate", headers=_auth_headers("tenant-a", role="viewer"), json={"subject_key": "user:regular-42"}).json()
    e2 = f25_client.post(f"{BASE_URL}/{flag_id}/evaluate", headers=_auth_headers("tenant-a", role="viewer"), json={"subject_key": "user:regular-42"}).json()
    assert e1["bucket_value"] == e2["bucket_value"]
    assert e1["enabled"] == e2["enabled"]

    # Kill-switch override via optimistic-locked PATCH
    assert f25_client.patch(f"{BASE_URL}/{flag_id}", headers=_auth_headers("tenant-a", role="editor"), json={"expected_version": 99, "kill_switch": True}).status_code == 409
    killed = f25_client.patch(f"{BASE_URL}/{flag_id}", headers=_auth_headers("tenant-a", role="editor"), json={"expected_version": 1, "kill_switch": True})
    assert killed.status_code == 200
    assert killed.json()["version"] == 2
    vip_killed = f25_client.post(f"{BASE_URL}/{flag_id}/evaluate", headers=_auth_headers("tenant-a", role="viewer"), json={"subject_key": "user:vip"})
    assert vip_killed.json()["enabled"] is False
    assert vip_killed.json()["reason"] == "KILL_SWITCH"

    assert f25_client.get(f"{BASE_URL}/{flag_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code == 404
    sse = f25_client.get(f"{BASE_URL}/{flag_id}/stream", headers=_auth_headers("tenant-a", role="viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    assert f25_client.delete(f"{BASE_URL}/{flag_id}", headers=_auth_headers("tenant-a", role="editor")).status_code == 403
    deleted = f25_client.delete(f"{BASE_URL}/{flag_id}", headers=_auth_headers("tenant-a", role="admin"))
    assert deleted.status_code == 200
    assert deleted.json()["evaluations_audit_preserved"] is True

    F25_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    assert f25_client.post(BASE_URL, headers=_auth_headers("tenant-rl", role="editor", idem="i-rl"), json=payload).status_code == 429
