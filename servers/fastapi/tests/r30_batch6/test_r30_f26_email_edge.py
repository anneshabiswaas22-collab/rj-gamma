"""Comprehensive positive & negative pytest suite for R30-F26 (Branded Email Edge & Inbound Reply Pipe)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch6.r30_f26_router import API_V2_R30_F26_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch1.r30_runtime_controls import SecretConfigurationError
from core.r30_batch6.r30_f26_email_edge import (
    EVENT_TYPE,
    F26_CIRCUIT_BREAKER,
    F26_RATE_LIMITER,
    SCHEMA_VERSION,
    compute_dkim_signature,
    compute_reply_to_token,
    evaluate_enqueue_sla,
    get_f26_signing_secret,
    verify_dkim_signature,
    verify_reply_to_token,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f26_email_edge import (
    RjGammaCommsDeliveryLogF26,  # noqa: F401
    RjGammaCommsReplyEventF26,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select

BASE_URL = "/api/v2/rj_gamma/r25-branded-email-edge-inbound-reply-pipe"


@pytest.fixture()
def f26_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f26-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f26-auth-secret-0123456789abcdef")
    F26_RATE_LIMITER.reset()
    F26_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f26_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F26_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client, session_maker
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


def test_f26_dkim_reply_token_and_sla_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f26-signing-secret-0123456789abcdef")
    sig = compute_dkim_signature(
        tenant_id="tenant-a",
        sender_domain="mail.example.com",
        recipient_email="user@example.org",
        subject="Hello",
        payload_hash="a" * 64,
    )
    assert sig.startswith("v1-hmac-sha256=")
    assert (
        verify_dkim_signature(
            signature=sig,
            tenant_id="tenant-a",
            sender_domain="mail.example.com",
            recipient_email="user@example.org",
            subject="Hello",
            payload_hash="a" * 64,
        )
        is True
    )
    assert (
        verify_dkim_signature(
            signature=sig[:-1] + ("0" if sig[-1] != "0" else "1"),
            tenant_id="tenant-a",
            sender_domain="mail.example.com",
            recipient_email="user@example.org",
            subject="Hello",
            payload_hash="a" * 64,
        )
        is False
    )

    token = compute_reply_to_token(delivery_id="eml_123", tenant_id="tenant-a")
    assert verify_reply_to_token(token=token, delivery_id="eml_123", tenant_id="tenant-a") is True
    assert verify_reply_to_token(token=token, delivery_id="eml_999", tenant_id="tenant-a") is False
    assert evaluate_enqueue_sla(119.9) is True
    assert evaluate_enqueue_sla(120.0) is False


@pytest.mark.parametrize("env_key", ["ENV", "ENVIRONMENT", "APP_ENV"])
def test_f26_signing_secret_fail_closed_in_production(
    monkeypatch: pytest.MonkeyPatch,
    env_key: str,
) -> None:
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("RJ_GAMMA_ENV", raising=False)
    monkeypatch.setenv(env_key, "production")

    with pytest.raises(SecretConfigurationError):
        get_f26_signing_secret()


def test_f26_auth_rbac_and_missing_idempotency(f26_env) -> None:
    client, _ = f26_env
    payload = {
        "sender_domain": "mail.example.com",
        "recipient_email": "bob@example.org",
        "subject": "Welcome",
    }

    unauth = client.post(BASE_URL, json=payload)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="idem-v1"),
        json=payload,
    )
    assert viewer.status_code == 403
    assert viewer.headers.get("cache-control") == "no-store"

    missing_idem = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json=payload,
    )
    assert missing_idem.status_code == 400
    assert missing_idem.headers.get("cache-control") == "no-store"


def test_f26_full_lifecycle_idor_reply_sse_cascade_delete_and_rate_limit(f26_env) -> None:
    client, session_maker = f26_env
    payload = {
        "sender_domain": "mail.acme.test",
        "recipient_email": "alice@example.org",
        "subject": "Quarterly Deck Ready",
        "body_text": "Your branded deck link is ready.",
        "mta_sts_mode": "enforce",
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f26-001")

    created = client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "QUEUED"
    assert body["dkim_valid"] is True
    assert body["checksum_valid"] is True
    assert body["enqueue_sla_ok"] is True
    delivery_id = body["delivery_id"]
    reply_token = body["reply_to_token"]
    dkim_sig = body["dkim_signature"]

    # Idempotent replay (200) and conflict (409)
    replay = client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers.get("cache-control") == "no-store"
    assert replay.headers.get("x-idempotent-replayed") == "true"

    conflict = client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "subject": "Different Subject"},
    )
    assert conflict.status_code == 409
    assert conflict.headers.get("cache-control") == "no-store"

    # List & Get
    listed = client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listed.status_code == 200
    assert listed.headers.get("cache-control") == "no-store"
    assert listed.json()["count"] == 1

    fetched = client.get(
        f"{BASE_URL}/{delivery_id}",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert fetched.status_code == 200
    assert fetched.headers.get("cache-control") == "no-store"

    # Cross-tenant IDOR 404
    idor = client.get(
        f"{BASE_URL}/{delivery_id}",
        headers=_auth_headers("tenant-b", role="viewer"),
    )
    assert idor.status_code == 404
    assert idor.headers.get("cache-control") == "no-store"

    # Optimistic lock conflict (409) & valid patch (200)
    stale_patch = client.patch(
        f"{BASE_URL}/{delivery_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 99, "status": "SENT"},
    )
    assert stale_patch.status_code == 409
    assert stale_patch.headers.get("cache-control") == "no-store"

    patched = client.patch(
        f"{BASE_URL}/{delivery_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "status": "SENT"},
    )
    assert patched.status_code == 200
    assert patched.headers.get("cache-control") == "no-store"
    assert patched.json()["version"] == 2
    assert patched.json()["status"] == "SENT"
    assert patched.json()["checksum_valid"] is True
    assert patched.json()["dkim_valid"] is True

    # Tampered inbound reply token rejected
    bad_token = client.post(
        f"{BASE_URL}/{delivery_id}/inbound-reply",
        headers=_auth_headers("tenant-a", role="editor"),
        json={
            "reply_to_token": "rpt1." + "0" * 64,
            "sender_email": "alice@example.org",
            "body_text": "Spoofed reply",
        },
    )
    assert bad_token.status_code == 403
    assert bad_token.headers.get("cache-control") == "no-store"

    # Tampered DKIM signature rejected
    bad_dkim = client.post(
        f"{BASE_URL}/{delivery_id}/inbound-reply",
        headers=_auth_headers("tenant-a", role="editor"),
        json={
            "reply_to_token": reply_token,
            "sender_email": "alice@example.org",
            "body_text": "Bad DKIM reply",
            "dkim_signature": "v1-hmac-sha256=" + "f" * 64,
        },
    )
    assert bad_dkim.status_code == 403
    assert bad_dkim.headers.get("cache-control") == "no-store"

    # Valid inbound reply verified & stored (reset circuit breaker after negative tests)
    F26_CIRCUIT_BREAKER.reset("tenant-a")
    updated_dkim_sig = patched.json()["dkim_signature"]
    assert updated_dkim_sig != dkim_sig or patched.json()["version"] == 2
    good_reply = client.post(
        f"{BASE_URL}/{delivery_id}/inbound-reply",
        headers=_auth_headers("tenant-a", role="editor"),
        json={
            "reply_to_token": reply_token,
            "sender_email": "alice@example.org",
            "body_text": "Got it, thank you!",
            "dkim_signature": updated_dkim_sig,
        },
    )
    assert good_reply.status_code == 200
    assert good_reply.headers.get("cache-control") == "no-store"
    assert good_reply.json()["reply_event"]["dkim_verified"] is True
    assert good_reply.json()["delivery"]["status"] == "REPLIED"

    # SSE stream
    sse = client.get(
        f"{BASE_URL}/{delivery_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert "text/event-stream" in sse.headers.get("content-type", "")
    assert EVENT_TYPE in sse.text

    # RBAC delete check (editor forbidden, admin succeeds)
    editor_del = client.delete(
        f"{BASE_URL}/{delivery_id}",
        headers=_auth_headers("tenant-a", role="editor"),
    )
    assert editor_del.status_code == 403
    assert editor_del.headers.get("cache-control") == "no-store"

    deleted = client.delete(
        f"{BASE_URL}/{delivery_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.headers.get("cache-control") == "no-store"
    assert deleted.json()["status"] == "DELETED"
    assert deleted.json()["deleted_reply_events"] == 1

    async def _count_remaining_replies() -> int:
        async with session_maker() as session:
            rows = (
                await session.execute(
                    select(RjGammaCommsReplyEventF26).where(
                        RjGammaCommsReplyEventF26.delivery_id == delivery_id
                    )
                )
            ).scalars().all()
            return len(rows)

    assert asyncio.run(_count_remaining_replies()) == 0

    # Rate limit 429
    F26_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json=payload,
    )
    assert rl.status_code == 429
    assert rl.headers.get("cache-control") == "no-store"
