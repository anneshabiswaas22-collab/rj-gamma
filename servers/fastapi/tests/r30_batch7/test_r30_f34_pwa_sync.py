"""Positive and negative regression tests for R30-F34 (Offline-First Responsive PWA & Push Alerts)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch7.r30_f34_router import API_V2_R30_F34_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch7.r30_f34_pwa_sync import (
    EVENT_TYPE,
    F34_CIRCUIT_BREAKER,
    F34_RATE_LIMITER,
    hash_push_endpoint,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f34_pwa_sync import (  # noqa: F401
    RjGammaMobileMutationsF34,
    RjGammaMobileSyncCursorsF34,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/offline-first-responsive-pwa-push-alerts"


@pytest.fixture()
def f34_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f34-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f34-sign-secret-0123456789abcdef")
    F34_CIRCUIT_BREAKER.reset()
    F34_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f34.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F34_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _hdrs(
    tenant_id: str = "tenant-a",
    role: str = "editor",
    idem: str | None = None,
) -> dict[str, str]:
    tok = issue_signed_bearer_token(
        actor_id=f"u-{tenant_id}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {tok}"}
    if idem:
        headers["Idempotency-Key"] = idem
    return headers


def test_f34_auth_rbac_gates_and_validation(f34_client: TestClient) -> None:
    raw_payload = {
        "device_id": "pixel-9-pro",
        "push_endpoint": "https://fcm.googleapis.com/fcm/send/secret-token-123",
        "pwa_score": 98,
    }

    r401 = f34_client.post(BASE_URL, json=raw_payload)
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f34_client.post(
        BASE_URL,
        headers=_hdrs(role="viewer", idem="f34-v1"),
        json=raw_payload,
    )
    assert r403.status_code == 403
    assert "no-store" in r403.headers.get("cache-control", "")

    r400_idem = f34_client.post(BASE_URL, headers=_hdrs(role="editor"), json=raw_payload)
    assert r400_idem.status_code == 400
    assert "no-store" in r400_idem.headers.get("cache-control", "")

    r400_score = f34_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f34-low-score"),
        json={**raw_payload, "pwa_score": 94},
    )
    assert r400_score.status_code == 400
    assert r400_score.json()["code"] == "R30_F34_PWA_SCORE_BELOW_GATE"

    r400_http = f34_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f34-http"),
        json={**raw_payload, "push_endpoint": "http://insecure.example/push"},
    )
    assert r400_http.status_code == 400
    assert r400_http.json()["code"] == "R30_F34_INVALID_PUSH_ENDPOINT"

    r422_extra = f34_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f34-extra"),
        json={**raw_payload, "unexpected_field": True},
    )
    assert r422_extra.status_code == 422


def test_f34_lifecycle_replay_queue_idor_lock_sse_and_delete(f34_client: TestClient) -> None:
    raw_endpoint = "https://fcm.googleapis.com/fcm/send/raw-secret-endpoint-xyz"
    payload = {
        "device_id": "ipad-pro-m4",
        "push_endpoint": raw_endpoint,
        "pwa_score": 97,
        "initial_cursor_seq": 2,
        "pending_mutations": [
            {"client_seq": 1, "entity_ref": "deck:old", "op_type": "UPSERT"},
            {"client_seq": 3, "entity_ref": "deck:q4", "op_type": "UPSERT"},
        ],
    }

    r1 = f34_client.post(
        BASE_URL,
        headers=_hdrs("tenant-a", "editor", "f34-idem-1"),
        json=payload,
    )
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    cursor_id = body["cursor_id"]
    assert body["cursor_seq"] == 3
    assert body["push_endpoint_hash"] == hash_push_endpoint(raw_endpoint)
    assert raw_endpoint not in r1.text
    assert verify_hmac_checksum(
        body["audit_checksum"],
        "tenant-a",
        "f34-idem-1",
        "SYNCED",
        body["payload_hash"],
    )

    # Idempotent replay returns 200 with same cursor_id
    r2 = f34_client.post(
        BASE_URL,
        headers=_hdrs("tenant-a", "editor", "f34-idem-1"),
        json=payload,
    )
    assert r2.status_code == 200
    assert r2.json()["cursor_id"] == cursor_id
    assert "no-store" in r2.headers.get("cache-control", "")

    # List endpoint
    lst = f34_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert lst.status_code == 200
    assert lst.json()["total"] == 1
    assert "no-store" in lst.headers.get("cache-control", "")

    # Cross-tenant IDOR blocked (404)
    idor = f34_client.get(f"{BASE_URL}/{cursor_id}", headers=_hdrs("tenant-b", "admin"))
    assert idor.status_code == 404
    assert "no-store" in idor.headers.get("cache-control", "")

    # Replay offline mutation queue advances cursor_seq monotonically
    replay = f34_client.post(
        f"{BASE_URL}/{cursor_id}/replay-queue",
        headers=_hdrs("tenant-a", "editor"),
        json={
            "mutations": [
                {"client_seq": 2, "entity_ref": "deck:stale", "op_type": "PATCH"},
                {"client_seq": 4, "entity_ref": "deck:q4", "op_type": "PATCH"},
                {"client_seq": 6, "entity_ref": "alert:push-1", "op_type": "ACK"},
            ]
        },
    )
    assert replay.status_code == 200
    assert "no-store" in replay.headers.get("cache-control", "")
    replayed_body = replay.json()
    assert replayed_body["cursor_seq"] == 6
    assert replayed_body["replayed_in_batch"] == 2
    assert replayed_body["skipped_in_batch"] == 1
    assert replayed_body["version"] == 2

    # Optimistic lock conflict (409) & valid patch (200)
    stale = f34_client.patch(
        f"{BASE_URL}/{cursor_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "PAUSED"},
    )
    assert stale.status_code == 409
    assert "no-store" in stale.headers.get("cache-control", "")

    ok_patch = f34_client.patch(
        f"{BASE_URL}/{cursor_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 2, "status": "ARCHIVED"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 3
    assert ok_patch.json()["status"] == "ARCHIVED"
    assert "no-store" in ok_patch.headers.get("cache-control", "")

    # SSE stream
    sse = f34_client.get(f"{BASE_URL}/{cursor_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    # Verify HMAC fails on tampered status
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f34-idem-1", "ARCHIVED", "abc")

    # Cascading delete
    deleted = f34_client.delete(f"{BASE_URL}/{cursor_id}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200
    assert "no-store" in deleted.headers.get("cache-control", "")
    assert f34_client.get(f"{BASE_URL}/{cursor_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f34_circuit_breaker_degraded_and_rate_limiter_429(
    f34_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for _ in range(5):
        F34_CIRCUIT_BREAKER.record_failure("tenant-cb")

    degraded = f34_client.post(
        BASE_URL,
        headers=_hdrs("tenant-cb", "editor", "f34-cb-1"),
        json={
            "device_id": "android-cb",
            "push_endpoint": "https://fcm.googleapis.com/fcm/send/cb-token",
            "pwa_score": 96,
            "pending_mutations": [
                {"client_seq": 5, "entity_ref": "deck:cb", "op_type": "UPSERT"}
            ],
        },
    )
    assert degraded.status_code == 201
    assert degraded.json()["degraded_fallback_used"] is True
    assert degraded.json()["status"] == "DEGRADED"
    assert degraded.json()["cursor_seq"] == 0

    monkeypatch.setattr(F34_RATE_LIMITER, "allow", lambda _tenant_id: False)
    r429 = f34_client.post(
        BASE_URL,
        headers=_hdrs("tenant-rl", "editor", "f34-rl-1"),
        json={
            "device_id": "iphone-rl",
            "push_endpoint": "https://web.push.apple.com/rl-token",
            "pwa_score": 99,
        },
    )
    assert r429.status_code == 429
    assert "no-store" in r429.headers.get("cache-control", "")
