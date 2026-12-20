"""Positive and negative regression tests for R30-F32 (Sandboxed Plugin & Marketplace Hook Runtime)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch7.r30_f32_router import API_V2_R30_F32_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch7.r30_f32_plugin_runtime import (
    F32_CIRCUIT_BREAKER,
    F32_RATE_LIMITER,
    verify_manifest_hmac,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f32_plugin_runtime import (
    RjGammaInstalledExtensionsF32,  # noqa: F401
    RjGammaPluginExecutionLogF32,  # noqa: F401
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/sandboxed-plugin-marketplace-hook-runtime"


@pytest.fixture()
def f32_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f32-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f32-sign-secret-0123456789abcdef")
    F32_CIRCUIT_BREAKER.reset()
    F32_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f32.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F32_ROUTER, prefix="/api/v2")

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


def test_f32_auth_rbac_idempotency_and_capability_sandbox(f32_client: TestClient) -> None:
    payload = {
        "plugin_slug": "pdf-watermark",
        "plugin_version": "1.2.0",
        "hook_event": "deck.exported",
        "capabilities": ["deck:read", "export:pdf"],
    }

    r401 = f32_client.post(BASE_URL, json=payload)
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f32_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="f32-v1"), json=payload)
    assert r403.status_code == 403
    assert "no-store" in r403.headers.get("cache-control", "")

    r400_idem = f32_client.post(BASE_URL, headers=_hdrs(role="editor"), json=payload)
    assert r400_idem.status_code == 400
    assert "no-store" in r400_idem.headers.get("cache-control", "")

    for bad_cap in ("shell:exec", "fs:root", "*", "deck:*"):
        bad_res = f32_client.post(
            BASE_URL,
            headers=_hdrs(role="editor", idem=f"f32-bad-{bad_cap}"),
            json={**payload, "capabilities": [bad_cap]},
        )
        assert bad_res.status_code == 400
        assert "no-store" in bad_res.headers.get("cache-control", "")

    extra_res = f32_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f32-extra"),
        json={**payload, "unexpected_field": True},
    )
    assert extra_res.status_code == 422
    assert "no-store" in extra_res.headers.get("cache-control", "")


def test_f32_lifecycle_invoke_idor_lock_sse_and_delete(f32_client: TestClient) -> None:
    payload = {
        "plugin_slug": "brand-themes",
        "plugin_version": "2.0.1",
        "hook_event": "deck.created",
        "capabilities": ["deck:read", "theme:read"],
    }
    r1 = f32_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f32-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    ext_id = body["extension_id"]
    assert body["cold_start_sla_ok"] is True
    assert verify_manifest_hmac(
        body["audit_checksum"],
        "tenant-a",
        "f32-idem-1",
        "ACTIVE",
        body["manifest_sha256"],
    )
    assert not verify_manifest_hmac("0" * 64, "tenant-a", "f32-idem-1", "ACTIVE", body["manifest_sha256"])

    # Idempotent replay
    r2 = f32_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f32-idem-1"), json=payload)
    assert r2.status_code == 200
    assert r2.json()["extension_id"] == ext_id

    # List endpoint
    listed = f32_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert listed.status_code == 200
    assert "no-store" in listed.headers.get("cache-control", "")
    assert listed.json()["total"] == 1

    # Cross-tenant IDOR blocked
    idor = f32_client.get(f"{BASE_URL}/{ext_id}", headers=_hdrs("tenant-b", "admin"))
    assert idor.status_code == 404
    assert "no-store" in idor.headers.get("cache-control", "")

    # Allowed hook invocation
    ok_invoke = f32_client.post(
        f"{BASE_URL}/{ext_id}/invoke",
        headers=_hdrs("tenant-a", "editor"),
        json={"hook_event": "deck.created", "required_capability": "deck:read", "payload": {"deck_id": "d1"}},
    )
    assert ok_invoke.status_code == 200
    assert "no-store" in ok_invoke.headers.get("cache-control", "")
    assert ok_invoke.json()["allowed"] is True
    assert ok_invoke.json()["cold_start_sla_ok"] is True

    # Denied hook invocation (capability not granted)
    denied_invoke = f32_client.post(
        f"{BASE_URL}/{ext_id}/invoke",
        headers=_hdrs("tenant-a", "editor"),
        json={"hook_event": "deck.created", "required_capability": "export:pdf", "payload": {"deck_id": "d1"}},
    )
    assert denied_invoke.status_code == 200
    assert denied_invoke.json()["allowed"] is False

    # Optimistic lock conflict (409) and valid patch (200)
    stale = f32_client.patch(
        f"{BASE_URL}/{ext_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 99, "status": "DISABLED"},
    )
    assert stale.status_code == 409
    assert "no-store" in stale.headers.get("cache-control", "")

    ok_patch = f32_client.patch(
        f"{BASE_URL}/{ext_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "DISABLED"},
    )
    assert ok_patch.status_code == 200
    assert "no-store" in ok_patch.headers.get("cache-control", "")
    assert ok_patch.json()["version"] == 2
    assert ok_patch.json()["status"] == "DISABLED"

    # SSE stream
    sse = f32_client.get(f"{BASE_URL}/{ext_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert "com.atelier.r30.sandboxed_plugin_marketplace_hook_runtime.v1" in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    # Cascading delete
    deleted = f32_client.delete(f"{BASE_URL}/{ext_id}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200
    assert "no-store" in deleted.headers.get("cache-control", "")
    assert f32_client.get(f"{BASE_URL}/{ext_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f32_rate_limiter_429(f32_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(F32_RATE_LIMITER, 'capacity', 5.0)
    monkeypatch.setattr(F32_RATE_LIMITER, 'refill_per_sec', 0.01)
    payload = {
        "plugin_slug": "rate-test",
        "plugin_version": "1.0.0",
        "hook_event": "deck.updated",
        "capabilities": ["deck:read"],
    }
    hit_429 = False
    for idx in range(15):
        res = f32_client.post(
            BASE_URL,
            headers=_hdrs("tenant-rate", "editor", f"rate-{idx}"),
            json=payload,
        )
        if res.status_code == 429:
            assert "no-store" in res.headers.get("cache-control", "")
            hit_429 = True
            break
    assert hit_429
