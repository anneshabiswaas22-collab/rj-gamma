"""Positive and negative pytest suite for R30-F04 (R17 Custom Illustration & Diagram Gen)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

import pytest
from api.v2.r30_batch1.r30_f04_router import API_V2_R30_F04_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch1.r30_f04_diagram_gen import (
    SSE_EVENT_TYPE,
    clear_degraded_tenants,
    enable_tenant_degraded_mode,
    ensure_f04_tables,
    verify_webhook_signature,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

BASE_PATH = "/rj_gamma/r17-custom-illustration-diagram-gen"


@pytest.fixture()
def f04_client() -> TestClient:
    """Create an isolated FastAPI TestClient backed by in-memory aiosqlite."""
    clear_degraded_tenants()
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    asyncio.run(ensure_f04_tables(engine))
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app = FastAPI()
    app.include_router(API_V2_R30_F04_ROUTER)
    app.dependency_overrides[get_async_session] = _override_session

    with TestClient(app) as client:
        yield client

    clear_degraded_tenants()
    asyncio.run(engine.dispose())


def _auth_headers(
    *,
    tenant_id: str = "tenant-alpha",
    actor_id: str = "user-1",
    roles: list[str] | None = None,
    idempotency_key: str | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=actor_id,
        tenant_id=tenant_id,
        roles=roles if roles is not None else ["editor"],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    if extra:
        headers.update(extra)
    return headers


def _sample_payload(
    *,
    prompt: str = "API Gateway -> Auth Service -> Diagram Engine -> Usage Ledger",
    diagram_type: str = "architecture",
    webhook_url: str | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "prompt": prompt,
        "diagram_type": diagram_type,
        "brand_colors": ["#1D4ED8", "#0F172A", "#F8FAFC"],
        "source_spans": [
            {
                "source_id": "doc-arch-01",
                "label": "Gateway Flow",
                "excerpt": "API Gateway routes verified requests to Diagram Engine.",
                "start_offset": 0,
                "end_offset": 56,
                "confidence": 0.94,
            }
        ],
    }
    if webhook_url is not None:
        body["webhook_url"] = webhook_url
    return body


def test_create_idempotent_replay_and_hmac_webhook(f04_client: TestClient) -> None:
    """POST creates (201), replays idempotently (200), and signs webhook with HMAC-SHA256."""
    payload = _sample_payload(webhook_url="https://hooks.example.com/r30-f04")
    headers = _auth_headers(idempotency_key="idem-create-001")

    res_create = f04_client.post(BASE_PATH, json=payload, headers=headers)
    assert res_create.status_code == 201
    created = res_create.json()
    assert created["tenant_id"] == "tenant-alpha"
    assert created["version"] == 1
    assert created["status"] == "completed"
    assert created["degraded_fallback_used"] is False
    assert 0.0 <= created["confidence_score"] <= 1.0
    assert created["svg_markup"].startswith("<svg ")
    assert len(created["grounded_spans"]) == 1
    assert created["grounded_spans"][0]["verified"] is True
    assert created["latency_ms"] >= 0.0

    envelope = created["webhook_envelope"]
    assert envelope is not None
    assert envelope["algorithm"] == "HMAC-SHA256"
    assert verify_webhook_signature(envelope) is True

    tampered = dict(envelope)
    tampered["signature"] = "0" * 64
    assert verify_webhook_signature(tampered) is False

    res_replay = f04_client.post(BASE_PATH, json=payload, headers=headers)
    assert res_replay.status_code == 200
    replayed = res_replay.json()
    assert replayed["id"] == created["id"]
    assert replayed["audit_checksum"] == created["audit_checksum"]

    usage_res = f04_client.get(
        f"{BASE_PATH}/usage",
        headers=_auth_headers(roles=["viewer"]),
    )
    assert usage_res.status_code == 200
    assert usage_res.json()["total_units_consumed"] == created["units_consumed"]
    assert usage_res.json()["ledger_entries"] == 1


def test_sse_stream_and_optimistic_lock_update(f04_client: TestClient) -> None:
    """GET /{id}/stream emits expected SSE event type and PATCH enforces optimistic locking."""
    create_res = f04_client.post(
        BASE_PATH,
        json=_sample_payload(),
        headers=_auth_headers(idempotency_key="idem-stream-001"),
    )
    assert create_res.status_code == 201
    diagram_id = create_res.json()["id"]

    stream_res = f04_client.get(
        f"{BASE_PATH}/{diagram_id}/stream",
        headers=_auth_headers(roles=["viewer"]),
    )
    assert stream_res.status_code == 200
    assert "text/event-stream" in stream_res.headers["content-type"]
    assert f"event: {SSE_EVENT_TYPE}" in stream_res.text
    assert '"stage": "completed"' in stream_res.text

    patch_ok = f04_client.patch(
        f"{BASE_PATH}/{diagram_id}",
        json={"expected_version": 1, "prompt": "Client -> Edge -> Engine -> Archive"},
        headers=_auth_headers(roles=["editor"]),
    )
    assert patch_ok.status_code == 200
    assert patch_ok.json()["version"] == 2

    patch_stale = f04_client.patch(
        f"{BASE_PATH}/{diagram_id}",
        json={"expected_version": 1, "prompt": "Stale version attempt"},
        headers=_auth_headers(roles=["editor"]),
    )
    assert patch_stale.status_code == 409
    assert patch_stale.json()["code"] == "VERSION_CONFLICT"


def test_per_tenant_degraded_fallback_fast_and_isolated(f04_client: TestClient) -> None:
    """Degraded mode applies strictly per-tenant and completes well under 500ms."""
    enable_tenant_degraded_mode("tenant-degraded")

    res_degraded = f04_client.post(
        BASE_PATH,
        json=_sample_payload(),
        headers=_auth_headers(
            tenant_id="tenant-degraded",
            idempotency_key="idem-deg-001",
        ),
    )
    assert res_degraded.status_code == 201
    deg_body = res_degraded.json()
    assert deg_body["degraded_fallback_used"] is True
    assert deg_body["status"] == "degraded"
    assert deg_body["latency_ms"] < 500.0

    res_healthy = f04_client.post(
        BASE_PATH,
        json=_sample_payload(),
        headers=_auth_headers(
            tenant_id="tenant-healthy",
            idempotency_key="idem-healthy-001",
        ),
    )
    assert res_healthy.status_code == 201
    healthy_body = res_healthy.json()
    assert healthy_body["degraded_fallback_used"] is False
    assert healthy_body["status"] == "completed"


def test_delete_preserves_immutable_usage_ledger(f04_client: TestClient) -> None:
    """Admin DELETE removes the diagram but NEVER decrements immutable tenant usage."""
    create_res = f04_client.post(
        BASE_PATH,
        json=_sample_payload(),
        headers=_auth_headers(roles=["editor"], idempotency_key="idem-del-001"),
    )
    assert create_res.status_code == 201
    diagram_id = create_res.json()["id"]
    units_before = create_res.json()["units_consumed"]

    usage_before = f04_client.get(
        f"{BASE_PATH}/usage",
        headers=_auth_headers(roles=["viewer"]),
    ).json()
    assert usage_before["total_units_consumed"] == units_before

    del_res = f04_client.delete(
        f"{BASE_PATH}/{diagram_id}",
        headers=_auth_headers(roles=["admin"]),
    )
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True
    assert del_res.json()["usage_preserved"] is True

    get_deleted = f04_client.get(
        f"{BASE_PATH}/{diagram_id}",
        headers=_auth_headers(roles=["viewer"]),
    )
    assert get_deleted.status_code == 404

    usage_after = f04_client.get(
        f"{BASE_PATH}/usage",
        headers=_auth_headers(roles=["viewer"]),
    ).json()
    assert usage_after["total_units_consumed"] == units_before
    assert usage_after["ledger_entries"] == 1


def test_auth_spoofed_headers_rbac_and_tenant_isolation(f04_client: TestClient) -> None:
    """Reject spoofed headers (401), header/query tenant mismatch (403), and RBAC violations (403)."""
    spoofed = {
        "x-tenant-id": "tenant-alpha",
        "x-actor-id": "spoofed-admin",
        "x-actor-roles": "admin",
        "x-actor-permissions": "all",
    }
    assert f04_client.get(BASE_PATH, headers=spoofed).status_code == 401
    assert (
        f04_client.post(
            BASE_PATH,
            json=_sample_payload(),
            headers={**spoofed, "Idempotency-Key": "idem-spoof"},
        ).status_code
        == 401
    )

    # x-tenant-id mismatch -> 403
    mismatch_res = f04_client.get(
        BASE_PATH,
        headers=_auth_headers(
            tenant_id="tenant-alpha",
            roles=["viewer"],
            extra={"x-tenant-id": "tenant-beta"},
        ),
    )
    assert mismatch_res.status_code == 403

    # Cross-tenant query param -> 403
    query_mismatch = f04_client.get(
        f"{BASE_PATH}?tenant_id=tenant-beta",
        headers=_auth_headers(tenant_id="tenant-alpha", roles=["viewer"]),
    )
    assert query_mismatch.status_code == 403

    # Viewer cannot create or update -> 403
    viewer_create = f04_client.post(
        BASE_PATH,
        json=_sample_payload(),
        headers=_auth_headers(roles=["viewer"], idempotency_key="idem-viewer-write"),
    )
    assert viewer_create.status_code == 403

    # Editor can create, but cannot delete -> 403
    editor_create = f04_client.post(
        BASE_PATH,
        json=_sample_payload(),
        headers=_auth_headers(roles=["editor"], idempotency_key="idem-editor-create"),
    )
    assert editor_create.status_code == 201
    diagram_id = editor_create.json()["id"]

    viewer_patch = f04_client.patch(
        f"{BASE_PATH}/{diagram_id}",
        json={"expected_version": 1, "prompt": "Unauthorized viewer edit"},
        headers=_auth_headers(roles=["viewer"]),
    )
    assert viewer_patch.status_code == 403

    editor_delete = f04_client.delete(
        f"{BASE_PATH}/{diagram_id}",
        headers=_auth_headers(roles=["editor"]),
    )
    assert editor_delete.status_code == 403

    # Cross-tenant direct GET cannot read tenant-alpha resource
    cross_get = f04_client.get(
        f"{BASE_PATH}/{diagram_id}",
        headers=_auth_headers(tenant_id="tenant-beta", roles=["admin"]),
    )
    assert cross_get.status_code == 404


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1/",
        "http://[::1]/webhook",
        "http://10.0.0.5/internal",
        "http://user:pass@hooks.example.com/cb",
        "ftp://hooks.example.com/cb",
        "http://service.internal/cb",
        "http://printer.local/cb",
    ],
)
def test_ssrf_webhook_urls_rejected_with_422(
    f04_client: TestClient,
    bad_url: str,
) -> None:
    """Strict SSRF validator rejects private, loopback, metadata, userinfo, and local URLs."""
    res = f04_client.post(
        BASE_PATH,
        json=_sample_payload(webhook_url=bad_url),
        headers=_auth_headers(idempotency_key=f"idem-ssrf-{hash(bad_url)}"),
    )
    assert res.status_code == 422


def test_idempotency_hash_mismatch_and_missing_key(f04_client: TestClient) -> None:
    """Missing Idempotency-Key returns 400; reusing a key with a new payload returns 409."""
    missing_key = f04_client.post(
        BASE_PATH,
        json=_sample_payload(),
        headers=_auth_headers(),
    )
    assert missing_key.status_code == 400

    first = f04_client.post(
        BASE_PATH,
        json=_sample_payload(prompt="Step One -> Step Two"),
        headers=_auth_headers(idempotency_key="idem-conflict-001"),
    )
    assert first.status_code == 201

    conflict = f04_client.post(
        BASE_PATH,
        json=_sample_payload(prompt="Completely Different Prompt -> Step Nine"),
        headers=_auth_headers(idempotency_key="idem-conflict-001"),
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"
