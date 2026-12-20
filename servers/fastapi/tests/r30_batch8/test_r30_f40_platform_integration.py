"""Positive and negative regression tests for R30-F40 (Final Platform Integration)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch8.r30_f40_router import API_V2_R30_F40_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch8.r30_f40_platform_integration import (
    F40_CIRCUIT_BREAKER,
    F40_RATE_LIMITER,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f40_platform_integration import (  # noqa: F401
    RjGammaPlatformHandoffEventF40,
    RjGammaPlatformIntegrationF40,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/final-platform-integration"


@pytest.fixture()
def f40_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f40-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f40-sign-secret-0123456789abcdef")
    F40_CIRCUIT_BREAKER.reset()
    F40_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f40.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F40_ROUTER, prefix="/api/v2")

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


def test_f40_auth_rbac_missing_idempotency_and_invalid_repo(f40_client: TestClient) -> None:
    assert f40_client.post(BASE_URL, json={"platform_id": "P5"}).status_code == 401
    assert f40_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="v1"), json={"platform_id": "P5"}).status_code == 403
    assert f40_client.post(BASE_URL, headers=_hdrs(role="editor"), json={"platform_id": "P5"}).status_code == 400
    assert (
        f40_client.post(
            BASE_URL,
            headers=_hdrs(role="editor", idem="bad-repo"),
            json={"platform_id": "P5", "participants": ["R99"]},
        ).status_code
        == 400
    )


def test_f40_lifecycle_handoff_idor_lock_sse_and_delete(f40_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"platform_id": "P5", "participants": ["R05", "R09", "R17", "R23", "R30", "R36"], "standalone_mode": True}
    r1 = f40_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f40-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    iid = r1.json()["integration_id"]

    # Idempotent replay
    r2 = f40_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f40-idem-1"), json=payload)
    assert r2.status_code == 200 and r2.json()["integration_id"] == iid

    # Cross-tenant IDOR blocked
    assert f40_client.get(f"{BASE_URL}/{iid}", headers=_hdrs("tenant-b", "admin")).status_code == 404

    # Handoff event
    hnd = f40_client.post(
        f"{BASE_URL}/{iid}/handoff",
        headers=_hdrs("tenant-a", "editor"),
        json={"source_repo": "R30", "target_repo": "R05"},
    )
    assert hnd.status_code == 200 and len(hnd.json()["handoffs"]) == 1

    # Optimistic lock conflict (409) & valid patch (200)
    assert (
        f40_client.patch(
            f"{BASE_URL}/{iid}",
            headers=_hdrs("tenant-a", "editor"),
            json={"expected_version": 1, "status": "STANDALONE_ONLY"},
        ).status_code
        == 409
    )
    ok = f40_client.patch(
        f"{BASE_URL}/{iid}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 2, "status": "STANDALONE_ONLY"},
    )
    assert ok.status_code == 200 and ok.json()["version"] == 3

    # SSE stream
    sse = f40_client.get(f"{BASE_URL}/{iid}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200 and "com.atelier.r30.final_platform_integration_p5_atelier.v1" in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f40-idem-1", "STANDALONE_ONLY", "abc")

    # Cascading delete
    assert f40_client.delete(f"{BASE_URL}/{iid}", headers=_hdrs("tenant-a", "editor")).status_code == 200
    assert f40_client.get(f"{BASE_URL}/{iid}", headers=_hdrs("tenant-a", "viewer")).status_code == 404

    # Deterministic 429 rate limiter check
    monkeypatch.setattr(F40_RATE_LIMITER, "capacity", 2.0)
    monkeypatch.setattr(F40_RATE_LIMITER, "refill_per_sec", 0.01)
    statuses = [
        f40_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", f"rl-{i}"), json=payload).status_code
        for i in range(5)
    ]
    assert 429 in statuses
