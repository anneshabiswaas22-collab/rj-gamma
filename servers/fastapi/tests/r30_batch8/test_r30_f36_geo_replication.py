"""Positive and negative regression tests for R30-F36 (Active-Active Multi-Region Geo-Replication)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import core.r30_batch8.r30_f36_geo_replication as f36_core
import pytest
from api.v2.r30_batch8.r30_f36_router import API_V2_R30_F36_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch8.r30_f36_geo_replication import (
    F36_CIRCUIT_BREAKER,
    F36_RATE_LIMITER,
    TenantTokenBucketLimiter,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f36_geo_replication import (  # noqa: F401
    RjGammaRegionalShardDirectoryF36,
    RjGammaReplicationLagEventF36,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/active-active-multi-region-geo-replication"


@pytest.fixture()
def f36_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f36-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f36-sign-secret-0123456789abcdef")
    F36_CIRCUIT_BREAKER.reset()
    F36_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f36.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F36_ROUTER, prefix="/api/v2")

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


def _valid_payload() -> dict:
    return {
        "home_region": "us-east-1",
        "replica_regions": ["eu-central-1", "ap-south-1"],
        "routing_mode": "active_active",
    }


def test_f36_auth_rbac_validation_and_bad_replica(f36_client: TestClient) -> None:
    r401 = f36_client.post(BASE_URL, json=_valid_payload())
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f36_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="f36-v1"), json=_valid_payload())
    assert r403.status_code == 403
    assert "no-store" in r403.headers.get("cache-control", "")

    r400_missing = f36_client.post(BASE_URL, headers=_hdrs(role="editor"), json=_valid_payload())
    assert r400_missing.status_code == 400
    assert "no-store" in r400_missing.headers.get("cache-control", "")

    bad_replica = {
        "home_region": "us-east-1",
        "replica_regions": ["us-east-1"],
        "routing_mode": "active_active",
    }
    r400_rep = f36_client.post(BASE_URL, headers=_hdrs(role="editor", idem="f36-rep"), json=bad_replica)
    assert r400_rep.status_code == 400
    assert r400_rep.json()["code"] == "R30_F36_INVALID_REPLICA"

    extra_field = _valid_payload()
    extra_field["unexpected"] = True
    r422 = f36_client.post(BASE_URL, headers=_hdrs(role="editor", idem="f36-extra"), json=extra_field)
    assert r422.status_code == 422


def test_f36_lifecycle_idempotency_failover_idor_lock_sse_and_delete(f36_client: TestClient) -> None:
    payload = _valid_payload()
    r1 = f36_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f36-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    assert body["home_region"] == "us-east-1"
    assert body["ttfb_sla_ok"] is True
    assert len(body["lag_events"]) == 2
    shard_id = body["shard_id"]

    # Idempotent replay returns 200 with same shard_id
    r2 = f36_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f36-idem-1"), json=payload)
    assert r2.status_code == 200
    assert r2.json()["shard_id"] == shard_id

    # List endpoint
    lst = f36_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert lst.status_code == 200
    assert "no-store" in lst.headers.get("cache-control", "")
    assert lst.json()["total"] == 1

    # Cross-tenant IDOR blocked
    assert f36_client.get(f"{BASE_URL}/{shard_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404

    # Failover promotion switches home_region to replica and increments version
    fo = f36_client.post(
        f"{BASE_URL}/{shard_id}/failover",
        headers=_hdrs("tenant-a", "editor"),
        json={"target_region": "eu-central-1", "reason": "region_outage_drill"},
    )
    assert fo.status_code == 200, fo.text
    assert "no-store" in fo.headers.get("cache-control", "")
    fo_body = fo.json()
    assert fo_body["home_region"] == "eu-central-1"
    assert "us-east-1" in fo_body["replica_regions"]
    assert fo_body["version"] == 2

    # Invalid failover target returns 400
    bad_fo = f36_client.post(
        f"{BASE_URL}/{shard_id}/failover",
        headers=_hdrs("tenant-a", "editor"),
        json={"target_region": "ap-northeast-1", "reason": "invalid_target"},
    )
    assert bad_fo.status_code == 400

    # Optimistic lock conflict (409) & valid patch (200)
    r409 = f36_client.patch(
        f"{BASE_URL}/{shard_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "DRAINING"},
    )
    assert r409.status_code == 409
    assert "no-store" in r409.headers.get("cache-control", "")

    ok_patch = f36_client.patch(
        f"{BASE_URL}/{shard_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 2, "status": "DRAINING"},
    )
    assert ok_patch.status_code == 200
    assert "no-store" in ok_patch.headers.get("cache-control", "")
    assert ok_patch.json()["version"] == 3
    assert ok_patch.json()["status"] == "DRAINING"

    # SSE stream
    sse = f36_client.get(f"{BASE_URL}/{shard_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert "com.atelier.r30.active_active_multi_region_geo_replication.v1" in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    # HMAC constant-time rejection
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f36-idem-1", "DRAINING", "eu-central-1", "abc")

    # Cascading delete
    r_del = f36_client.delete(f"{BASE_URL}/{shard_id}", headers=_hdrs("tenant-a", "editor"))
    assert r_del.status_code == 200
    assert "no-store" in r_del.headers.get("cache-control", "")
    assert f36_client.get(f"{BASE_URL}/{shard_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f36_rate_limiter_429_and_circuit_breaker_degraded(
    f36_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tight = TenantTokenBucketLimiter(capacity=1, refill_per_sec=0.0)
    monkeypatch.setattr(f36_core, "F36_RATE_LIMITER", tight)

    r1 = f36_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", "f36-rl-1"), json=_valid_payload())
    assert r1.status_code == 201
    r429 = f36_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", "f36-rl-2"), json=_valid_payload())
    assert r429.status_code == 429
    assert "no-store" in r429.headers.get("cache-control", "")
    assert r429.json()["code"] == "R30_F36_RATE_LIMITED"

    # Circuit breaker opens after 5 failures and triggers active_passive degraded fallback
    for _ in range(5):
        F36_CIRCUIT_BREAKER.record_failure("tenant-cb")
    monkeypatch.setattr(f36_core, "F36_RATE_LIMITER", TenantTokenBucketLimiter())
    r_deg = f36_client.post(BASE_URL, headers=_hdrs("tenant-cb", "editor", "f36-cb-1"), json=_valid_payload())
    assert r_deg.status_code == 201
    assert r_deg.json()["degraded_fallback_used"] is True
    assert r_deg.json()["routing_mode"] == "active_passive"
