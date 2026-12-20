"""Positive and negative regression tests for R30-F39 (Standalone Desktop Application)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import core.r30_batch8.r30_f39_standalone_desktop as f39_core
import pytest
from api.v2.r30_batch8.r30_f39_router import API_V2_R30_F39_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch8.r30_f39_standalone_desktop import (
    F39_CIRCUIT_BREAKER,
    F39_RATE_LIMITER,
    TenantTokenBucketLimiter,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f39_standalone_desktop import (  # noqa: F401
    RjGammaDesktopDeviceSyncF39,
    RjGammaDesktopWatcherEventF39,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/standalone-desktop-application"
HASH_A = "a" * 64
HASH_B = "b" * 64
HASH_C = "c" * 64


@pytest.fixture()
def f39_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f39-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f39-sign-secret-0123456789abcdef")
    F39_CIRCUIT_BREAKER.reset()
    F39_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f39.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F39_ROUTER, prefix="/api/v2")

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


def _valid_payload() -> dict[str, Any]:
    return {
        "platform_os": "macos",
        "app_version": "1.4.2",
        "airgapped_mode": False,
        "delta_cursor": 0,
        "keychain_bound": True,
        "watcher_events": [
            {"file_hash_sha256": HASH_A, "event_kind": "created"},
            {"file_hash_sha256": HASH_A.upper(), "event_kind": "modified"},
        ],
    }


def test_f39_auth_rbac_missing_idempotency_and_validation(f39_client: TestClient) -> None:
    r401 = f39_client.post(BASE_URL, json=_valid_payload())
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f39_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="f39-v1"), json=_valid_payload())
    assert r403.status_code == 403
    assert "no-store" in r403.headers.get("cache-control", "")

    r400 = f39_client.post(BASE_URL, headers=_hdrs(role="editor"), json=_valid_payload())
    assert r400.status_code == 400
    assert r400.json()["code"] == "R30_MISSING_IDEMPOTENCY_KEY"
    assert "no-store" in r400.headers.get("cache-control", "")

    extra_payload = _valid_payload()
    extra_payload["unexpected_field"] = True
    r422_extra = f39_client.post(BASE_URL, headers=_hdrs(role="editor", idem="f39-extra"), json=extra_payload)
    assert r422_extra.status_code == 422
    assert "no-store" in r422_extra.headers.get("cache-control", "")

    bad_hash_payload = _valid_payload()
    bad_hash_payload["watcher_events"] = [{"file_hash_sha256": "not-a-sha256", "event_kind": "created"}]
    r422_hash = f39_client.post(BASE_URL, headers=_hdrs(role="editor", idem="f39-badhash"), json=bad_hash_payload)
    assert r422_hash.status_code == 422
    assert "no-store" in r422_hash.headers.get("cache-control", "")


def test_f39_lifecycle_idempotency_delta_sync_idor_lock_sse_and_delete(f39_client: TestClient) -> None:
    payload = _valid_payload()
    r1 = f39_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f39-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    assert body["contract_version"] == "contracts.desktop.shell.v1"
    assert len(body["watcher_events"]) == 1
    assert body["watcher_events"][0]["reconciled"] is False
    device_id = body["device_id"]

    assert verify_hmac_checksum(
        body["audit_checksum"],
        "tenant-a",
        "f39-idem-1",
        body["status"],
        body["delta_cursor"],
        body["payload_hash"],
    )
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f39-idem-1", body["status"], 0, body["payload_hash"])

    # Idempotent replay returns 200 and same device_id
    r2 = f39_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f39-idem-1"), json=payload)
    assert r2.status_code == 200
    assert "no-store" in r2.headers.get("cache-control", "")
    assert r2.json()["device_id"] == device_id

    # List devices
    r_list = f39_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert r_list.status_code == 200
    assert "no-store" in r_list.headers.get("cache-control", "")
    assert r_list.json()["total"] == 1

    # Cross-tenant IDOR blocked on all item routes
    assert f39_client.get(f"{BASE_URL}/{device_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404
    assert (
        f39_client.patch(
            f"{BASE_URL}/{device_id}",
            headers=_hdrs("tenant-b", "admin"),
            json={"expected_version": 1, "status": "PAUSED"},
        ).status_code
        == 404
    )
    assert (
        f39_client.post(
            f"{BASE_URL}/{device_id}/sync-delta",
            headers=_hdrs("tenant-b", "admin"),
            json={"remote_cursor": 0, "events": []},
        ).status_code
        == 404
    )
    assert f39_client.delete(f"{BASE_URL}/{device_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404

    # Sync delta reconciles pending HASH_A, dedupes duplicate HASH_A, adds HASH_B & HASH_C, advances cursor
    sync_res = f39_client.post(
        f"{BASE_URL}/{device_id}/sync-delta",
        headers=_hdrs("tenant-a", "editor"),
        json={
            "expected_version": 1,
            "remote_cursor": 2,
            "events": [
                {"file_hash_sha256": HASH_A, "event_kind": "modified"},
                {"file_hash_sha256": HASH_B, "event_kind": "created"},
                {"file_hash_sha256": HASH_C, "event_kind": "renamed"},
            ],
        },
    )
    assert sync_res.status_code == 200, sync_res.text
    assert "no-store" in sync_res.headers.get("cache-control", "")
    sync_body = sync_res.json()
    assert sync_body["version"] == 2
    assert sync_body["delta_cursor"] == 5
    assert sync_body["sync_summary"]["reconciled_count"] == 3
    assert sync_body["sync_summary"]["deduped_count"] == 1
    assert sync_body["sync_summary"]["conflict_diff"]["has_conflict"] is True
    assert sync_body["sync_summary"]["conflict_diff"]["resolution_strategy"] == "remote_rebase_then_merge"
    assert all(ev["reconciled"] is True for ev in sync_body["watcher_events"])

    # Optimistic lock conflict (409) on PATCH and valid PATCH (200)
    r409 = f39_client.patch(
        f"{BASE_URL}/{device_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "PAUSED"},
    )
    assert r409.status_code == 409
    assert "no-store" in r409.headers.get("cache-control", "")

    ok_patch = f39_client.patch(
        f"{BASE_URL}/{device_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 2, "status": "PAUSED", "airgapped_mode": True},
    )
    assert ok_patch.status_code == 200
    assert "no-store" in ok_patch.headers.get("cache-control", "")
    assert ok_patch.json()["version"] == 3
    assert ok_patch.json()["airgapped_mode"] is True

    # SSE stream
    sse = f39_client.get(f"{BASE_URL}/{device_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert "com.atelier.r30.standalone_desktop_application.v1" in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    # Cascading delete
    del_res = f39_client.delete(f"{BASE_URL}/{device_id}", headers=_hdrs("tenant-a", "editor"))
    assert del_res.status_code == 200
    assert "no-store" in del_res.headers.get("cache-control", "")
    assert f39_client.get(f"{BASE_URL}/{device_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f39_rate_limiter_429_and_circuit_breaker_degraded_fallback(
    f39_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tight_limiter = TenantTokenBucketLimiter(capacity=1, refill_per_sec=0.0)
    monkeypatch.setattr(f39_core, "F39_RATE_LIMITER", tight_limiter)

    r_ok = f39_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", "f39-rl-1"), json=_valid_payload())
    assert r_ok.status_code == 201
    assert "no-store" in r_ok.headers.get("cache-control", "")

    r_429 = f39_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", "f39-rl-2"), json=_valid_payload())
    assert r_429.status_code == 429
    assert r_429.json()["code"] == "R30_F39_RATE_LIMITED"
    assert "no-store" in r_429.headers.get("cache-control", "")

    # Circuit breaker opens after 5 failures within 30s and marks degraded fallback
    fresh_limiter = TenantTokenBucketLimiter(capacity=10, refill_per_sec=10.0)
    monkeypatch.setattr(f39_core, "F39_RATE_LIMITER", fresh_limiter)
    for _ in range(5):
        F39_CIRCUIT_BREAKER.record_failure("tenant-cb")
    r_deg = f39_client.post(BASE_URL, headers=_hdrs("tenant-cb", "editor", "f39-cb-1"), json=_valid_payload())
    assert r_deg.status_code == 201
    assert r_deg.json()["degraded_fallback_used"] is True
    assert r_deg.json()["status"] == "DEGRADED"
