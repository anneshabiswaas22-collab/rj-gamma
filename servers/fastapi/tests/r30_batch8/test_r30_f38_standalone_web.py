"""Positive and negative regression tests for R30-F38 (Standalone Web Application)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import core.r30_batch8.r30_f38_standalone_web as f38_core
import pytest
from api.v2.r30_batch8.r30_f38_router import API_V2_R30_F38_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch8.r30_f38_standalone_web import (
    F38_CIRCUIT_BREAKER,
    F38_RATE_LIMITER,
    TenantTokenBucketLimiter,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f38_standalone_web import (  # noqa: F401
    RjGammaStandaloneWebShellF38,
    RjGammaWebOnboardingStepF38,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/standalone-web-application"


@pytest.fixture()
def f38_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f38-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f38-sign-secret-0123456789abcdef")
    F38_CIRCUIT_BREAKER.reset()
    F38_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f38.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F38_ROUTER, prefix="/api/v2")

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


def _valid_payload() -> dict[str, object]:
    return {
        "workspace_name": "Acme Product Studio",
        "active_route": "/decks",
        "dtcg_theme_version": "1.2.0",
        "wcag_aa_verified": True,
    }


def test_f38_auth_rbac_missing_idempotency_and_invalid_inputs(f38_client: TestClient) -> None:
    r401 = f38_client.post(BASE_URL, json=_valid_payload())
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f38_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="f38-v1"), json=_valid_payload())
    assert r403.status_code == 403
    assert "no-store" in r403.headers.get("cache-control", "")

    r400_idem = f38_client.post(BASE_URL, headers=_hdrs(role="editor"), json=_valid_payload())
    assert r400_idem.status_code == 400
    assert r400_idem.json()["code"] == "R30_MISSING_IDEMPOTENCY_KEY"
    assert "no-store" in r400_idem.headers.get("cache-control", "")

    bad_route = _valid_payload()
    bad_route["active_route"] = "/admin/unknown"
    r400_route = f38_client.post(BASE_URL, headers=_hdrs(role="editor", idem="f38-bad-route"), json=bad_route)
    assert r400_route.status_code == 400
    assert r400_route.json()["code"] == "R30_F38_INVALID_ROUTE"
    assert "no-store" in r400_route.headers.get("cache-control", "")


def test_f38_lifecycle_onboarding_palette_idor_lock_sse_and_delete(f38_client: TestClient) -> None:
    payload = _valid_payload()
    r1 = f38_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f38-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    assert body["contract_id"] == "contracts.ui.webshell.npm.v1"
    assert body["onboarding_completed_pct"] == 0.0
    assert len(body["onboarding_steps"]) == 5
    shell_id = body["shell_id"]

    # Idempotent replay
    r2 = f38_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f38-idem-1"), json=payload)
    assert r2.status_code == 200
    assert r2.json()["shell_id"] == shell_id
    assert "no-store" in r2.headers.get("cache-control", "")

    # List endpoint
    listed = f38_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert "no-store" in listed.headers.get("cache-control", "")

    # Cross-tenant IDOR blocked (404)
    assert f38_client.get(f"{BASE_URL}/{shell_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404
    assert (
        f38_client.get(f"{BASE_URL}/{shell_id}/command-palette", headers=_hdrs("tenant-b", "admin")).status_code
        == 404
    )

    # Command palette role filtering
    viewer_palette = f38_client.get(f"{BASE_URL}/{shell_id}/command-palette", headers=_hdrs("tenant-a", "viewer"))
    assert viewer_palette.status_code == 200
    assert "no-store" in viewer_palette.headers.get("cache-control", "")
    viewer_routes = {c["route"] for c in viewer_palette.json()["commands"]}
    assert "/decks" in viewer_routes
    assert "/editor/:id" not in viewer_routes

    editor_palette = f38_client.get(f"{BASE_URL}/{shell_id}/command-palette", headers=_hdrs("tenant-a", "editor"))
    assert editor_palette.status_code == 200
    editor_routes = {c["route"] for c in editor_palette.json()["commands"]}
    assert "/editor/:id" in editor_routes
    assert "/brands" in editor_routes

    # Invalid onboarding step rejected
    bad_step = f38_client.post(
        f"{BASE_URL}/{shell_id}/complete-step",
        headers=_hdrs("tenant-a", "editor"),
        json={"step_key": "nonexistent_step"},
    )
    assert bad_step.status_code == 400
    assert bad_step.json()["code"] == "R30_F38_INVALID_STEP"

    # Complete onboarding step -> 20%
    step_ok = f38_client.post(
        f"{BASE_URL}/{shell_id}/complete-step",
        headers=_hdrs("tenant-a", "editor"),
        json={"step_key": "create_workspace", "expected_version": 1},
    )
    assert step_ok.status_code == 200
    assert step_ok.json()["onboarding_completed_pct"] == 20.0
    assert step_ok.json()["version"] == 2
    assert "no-store" in step_ok.headers.get("cache-control", "")

    # Complete remaining steps -> 100% and READY status
    for sk in ("connect_brand", "create_first_deck", "preview_present", "verify_command_palette"):
        resp = f38_client.post(
            f"{BASE_URL}/{shell_id}/complete-step",
            headers=_hdrs("tenant-a", "editor"),
            json={"step_key": sk},
        )
        assert resp.status_code == 200
    assert resp.json()["onboarding_completed_pct"] == 100.0
    assert resp.json()["status"] == "READY"
    current_version = resp.json()["version"]

    # Optimistic lock conflict (409) & valid patch (200)
    conflict = f38_client.patch(
        f"{BASE_URL}/{shell_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "active_route": "/brands"},
    )
    assert conflict.status_code == 409
    assert "no-store" in conflict.headers.get("cache-control", "")

    ok_patch = f38_client.patch(
        f"{BASE_URL}/{shell_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": current_version, "active_route": "/brands"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["active_route"] == "/brands"
    assert ok_patch.json()["version"] == current_version + 1
    assert "no-store" in ok_patch.headers.get("cache-control", "")

    # SSE stream
    sse = f38_client.get(f"{BASE_URL}/{shell_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert "com.atelier.r30.standalone_web_application.v1" in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f38-idem-1", "READY", "abc")

    # Cascading delete
    deleted = f38_client.delete(f"{BASE_URL}/{shell_id}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200
    assert "no-store" in deleted.headers.get("cache-control", "")
    assert f38_client.get(f"{BASE_URL}/{shell_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f38_rate_limiter_429_and_circuit_breaker_fallback(
    f38_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tight_limiter = TenantTokenBucketLimiter(capacity=1, refill_per_sec=0.0)
    monkeypatch.setattr(f38_core, "F38_RATE_LIMITER", tight_limiter)

    r_ok = f38_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", "f38-rl-1"), json=_valid_payload())
    assert r_ok.status_code == 201

    r_429 = f38_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", "f38-rl-2"), json=_valid_payload())
    assert r_429.status_code == 429
    assert r_429.json()["code"] == "R30_F38_RATE_LIMITED"
    assert "no-store" in r_429.headers.get("cache-control", "")

    # Reset limiter and open circuit breaker for tenant-cb
    monkeypatch.setattr(f38_core, "F38_RATE_LIMITER", TenantTokenBucketLimiter(capacity=10, refill_per_sec=10.0))
    for _ in range(5):
        F38_CIRCUIT_BREAKER.record_failure("tenant-cb")
    cb_payload = _valid_payload()
    cb_payload["active_route"] = "/brands"
    r_cb = f38_client.post(BASE_URL, headers=_hdrs("tenant-cb", "editor", "f38-cb-1"), json=cb_payload)
    assert r_cb.status_code == 201
    assert r_cb.json()["degraded_fallback_used"] is True
    assert r_cb.json()["active_route"] == "/decks"
