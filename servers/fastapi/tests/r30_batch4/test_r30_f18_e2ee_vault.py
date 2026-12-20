"""Comprehensive positive & negative regression tests for R30-F18 (R08 Zero-Knowledge E2EE Sensitive Vault Mode)."""

from __future__ import annotations

import asyncio
import base64
import time

import pytest
from api.v2.r30_batch4.r30_f18_router import API_V2_R30_F18_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch4.r30_f18_e2ee_vault import (
    EVENT_TYPE,
    F18_RATE_LIMITER,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f18_e2ee_vault import (  # noqa: F401
    RjGammaSecurityAuditLedgerF18,
    RjGammaVaultAccessEventF18,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r08-zero-knowledge-e2ee-sensitive-vault-mode"
VALID_KEY_B64 = base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("ascii")
WRONG_KEY_B64 = base64.b64encode(b"fedcba9876543210fedcba9876543210").decode("ascii")


@pytest.fixture()
def f18_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f18-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f18-auth-secret-0123456789abcdef")
    F18_RATE_LIMITER.reset()

    db_path = tmp_path / "f18_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F18_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None, actor: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(actor_id=actor or f"usr_{tenant_id}_{role}", tenant_id=tenant_id, roles=[role])
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f18_auth_and_aes256_gcm_roundtrip_with_zanzibar_rebac(f18_client: TestClient) -> None:
    assert f18_client.post(BASE_URL, json={"vault_name": "board-deck"}).status_code == 401
    assert f18_client.post(BASE_URL, headers=_auth_headers("tenant-a", role="viewer", idem="v1"), json={"vault_name": "board-deck", "plaintext_secret": "s", "client_wrapping_key_b64": VALID_KEY_B64}).status_code == 403

    payload = {
        "vault_name": "q4-mna-board-vault",
        "plaintext_secret": "CONFIDENTIAL: Acquisition valuation $142M",
        "client_wrapping_key_b64": VALID_KEY_B64,
        "key_id": "kek-2026-q4",
        "rebac_edges": [{"subject": "user:bob", "relation": "member", "target": "group:deal-team"}],
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f18-001", actor="user:alice")
    created = f18_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["cipher_algorithm"] == "AES-256-GCM"
    assert "CONFIDENTIAL" not in body["ciphertext_b64"]
    assert body["checksum_valid"] is True
    vault_id = body["vault_id"]

    replay = f18_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"
    assert f18_client.post(BASE_URL, headers=headers, json={**payload, "vault_name": "other"}).status_code == 409

    dec = f18_client.post(
        f"{BASE_URL}/{vault_id}/decrypt",
        headers=_auth_headers("tenant-a", role="viewer"),
        json={"actor_subject": "user:alice", "required_relation": "decryptor", "client_wrapping_key_b64": VALID_KEY_B64},
    )
    assert dec.status_code == 200
    assert dec.json()["plaintext_secret"] == payload["plaintext_secret"]
    assert dec.json()["sla_under_6ms"] is True

    wrong = f18_client.post(
        f"{BASE_URL}/{vault_id}/decrypt",
        headers=_auth_headers("tenant-a", role="viewer"),
        json={"actor_subject": "user:alice", "required_relation": "decryptor", "client_wrapping_key_b64": WRONG_KEY_B64},
    )
    assert wrong.status_code == 403

    denied = f18_client.post(
        f"{BASE_URL}/{vault_id}/decrypt",
        headers=_auth_headers("tenant-a", role="viewer"),
        json={"actor_subject": "user:eve", "required_relation": "decryptor", "client_wrapping_key_b64": VALID_KEY_B64},
    )
    assert denied.status_code == 403

    assert f18_client.get(f"{BASE_URL}/{vault_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code == 404
    assert f18_client.patch(f"{BASE_URL}/{vault_id}", headers=_auth_headers("tenant-a", role="editor"), json={"expected_version": 99, "status": "LOCKED"}).status_code == 409
    patched = f18_client.patch(f"{BASE_URL}/{vault_id}", headers=_auth_headers("tenant-a", role="editor"), json={"expected_version": 1, "status": "LOCKED"})
    assert patched.status_code == 200
    assert patched.json()["version"] == 2

    sse = f18_client.get(f"{BASE_URL}/{vault_id}/stream", headers=_auth_headers("tenant-a", role="viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    deg = f18_client.post(
        BASE_URL,
        headers={**_auth_headers("tenant-a", role="editor", idem="idem-f18-deg"), "X-Simulate-Vault-Degradation": "true"},
        json=payload,
    )
    assert deg.status_code == 201
    assert deg.json()["status"] == "DEGRADED_FALLBACK"

    assert f18_client.delete(f"{BASE_URL}/{vault_id}", headers=_auth_headers("tenant-a", role="editor")).status_code == 403
    deleted = f18_client.delete(f"{BASE_URL}/{vault_id}", headers=_auth_headers("tenant-a", role="admin"))
    assert deleted.status_code == 200
    assert deleted.json()["audit_events_preserved"] is True

    F18_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    assert f18_client.post(BASE_URL, headers=_auth_headers("tenant-rl", role="editor", idem="i-rl"), json=payload).status_code == 429
