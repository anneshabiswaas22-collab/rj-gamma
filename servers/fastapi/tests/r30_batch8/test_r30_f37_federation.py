"""Positive and negative regression tests for R30-F37 (Cross-Org Federated Sharing & Data Marketplace)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import core.r30_batch8.r30_f37_federation as f37_core
import pytest
from api.v2.r30_batch8.r30_f37_router import API_V2_R30_F37_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch8.r30_f37_federation import (
    EVENT_TYPE,
    F37_CIRCUIT_BREAKER,
    F37_RATE_LIMITER,
    TenantTokenBucketLimiter,
    hash_negotiated_token,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f37_federation import (  # noqa: F401
    RjGammaEcosystemFederationLinksF37,
    RjGammaFederationListingF37,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/cross-org-federated-sharing-data-marketplace"


@pytest.fixture()
def f37_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f37-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f37-sign-secret-0123456789abcdef")
    F37_CIRCUIT_BREAKER.reset()
    F37_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f37.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F37_ROUTER, prefix="/api/v2")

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


def _valid_payload(raw_token: str = "super-secret-handshake-token-1234") -> dict:
    return {
        "partner_org_id": "partner-acme-corp",
        "requested_capabilities": ["decks:read", "templates:import", "themes:share"],
        "handshake_token": raw_token,
        "listings": [
            {"asset_slug": "board-deck-v2", "license_tier": "enterprise", "active": True},
        ],
    }


def test_f37_auth_rbac_missing_idempotency_and_validation(f37_client: TestClient) -> None:
    r401 = f37_client.post(BASE_URL, json=_valid_payload())
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f37_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="f37-v1"), json=_valid_payload())
    assert r403.status_code == 403
    assert "no-store" in r403.headers.get("cache-control", "")

    r400 = f37_client.post(BASE_URL, headers=_hdrs(role="editor"), json=_valid_payload())
    assert r400.status_code == 400
    assert r400.json()["code"] == "R30_MISSING_IDEMPOTENCY_KEY"
    assert "no-store" in r400.headers.get("cache-control", "")

    extra_field = _valid_payload()
    extra_field["unexpected"] = True
    r422 = f37_client.post(BASE_URL, headers=_hdrs(role="editor", idem="f37-extra"), json=extra_field)
    assert r422.status_code == 422
    assert "no-store" in r422.headers.get("cache-control", "")


def test_f37_lifecycle_negotiate_idor_lock_sse_and_delete(f37_client: TestClient) -> None:
    raw_token = "raw-federation-secret-token-xyz987"
    payload = _valid_payload(raw_token=raw_token)
    r1 = f37_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f37-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    assert raw_token not in r1.text
    assert body["negotiated_token_hash"] == hash_negotiated_token(raw_token)
    assert body["handshake_sla_ok"] is True
    assert body["shared_capabilities"] == ["decks:read", "templates:import", "themes:share"]
    assert len(body["listings"]) == 1
    assert verify_hmac_checksum(body["audit_checksum"], "tenant-a", "f37-idem-1", "ACTIVE", body["payload_hash"])
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f37-idem-1", "ACTIVE", body["payload_hash"])
    link_id = body["link_id"]

    # Idempotent replay returns 200 with identical link_id
    r2 = f37_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f37-idem-1"), json=payload)
    assert r2.status_code == 200
    assert r2.json()["link_id"] == link_id
    assert "no-store" in r2.headers.get("cache-control", "")

    # List endpoint
    lst = f37_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert lst.status_code == 200
    assert lst.json()["total"] == 1
    assert "no-store" in lst.headers.get("cache-control", "")

    # Cross-tenant IDOR blocked (404)
    assert f37_client.get(f"{BASE_URL}/{link_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404
    assert (
        f37_client.post(
            f"{BASE_URL}/{link_id}/negotiate",
            headers=_hdrs("tenant-b", "admin"),
            json={"partner_capabilities": ["decks:read"]},
        ).status_code
        == 404
    )
    assert f37_client.delete(f"{BASE_URL}/{link_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404

    # Empty capability intersection rejected with 400
    bad_neg = f37_client.post(
        f"{BASE_URL}/{link_id}/negotiate",
        headers=_hdrs("tenant-a", "editor"),
        json={"partner_capabilities": ["datasets:query"]},
    )
    assert bad_neg.status_code == 400
    assert bad_neg.json()["code"] == "R30_F37_NO_COMMON_CAPABILITY"
    assert "no-store" in bad_neg.headers.get("cache-control", "")

    # Valid capability negotiation narrows capabilities & bumps version
    neg = f37_client.post(
        f"{BASE_URL}/{link_id}/negotiate",
        headers=_hdrs("tenant-a", "editor"),
        json={"partner_capabilities": ["decks:read", "datasets:query"]},
    )
    assert neg.status_code == 200
    assert neg.json()["shared_capabilities"] == ["decks:read"]
    assert neg.json()["version"] == 2
    assert neg.json()["negotiated_token_hash"] != body["negotiated_token_hash"]
    assert "no-store" in neg.headers.get("cache-control", "")

    # Optimistic locking conflict (409) & valid patch (200)
    conflict = f37_client.patch(
        f"{BASE_URL}/{link_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "SUSPENDED"},
    )
    assert conflict.status_code == 409
    assert "no-store" in conflict.headers.get("cache-control", "")

    ok_patch = f37_client.patch(
        f"{BASE_URL}/{link_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 2, "status": "SUSPENDED"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 3
    assert ok_patch.json()["status"] == "SUSPENDED"
    assert "no-store" in ok_patch.headers.get("cache-control", "")

    # SSE stream emits CloudEvents 1.0 payload
    sse = f37_client.get(f"{BASE_URL}/{link_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    # Cascading delete
    deleted = f37_client.delete(f"{BASE_URL}/{link_id}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200
    assert "no-store" in deleted.headers.get("cache-control", "")
    assert f37_client.get(f"{BASE_URL}/{link_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f37_rate_limiter_returns_429(f37_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    tight_limiter = TenantTokenBucketLimiter(capacity=1, refill_per_sec=0.0)
    monkeypatch.setattr(f37_core, "F37_RATE_LIMITER", tight_limiter)

    r1 = f37_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", "f37-rl-1"), json=_valid_payload())
    assert r1.status_code == 201

    r2 = f37_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", "f37-rl-2"), json=_valid_payload())
    assert r2.status_code == 429
    assert r2.json()["code"] == "R30_F37_RATE_LIMITED"
    assert "no-store" in r2.headers.get("cache-control", "")
