"""Comprehensive positive & negative regression tests for R30-F16 (Frozen v1.0 OpenAPI/gRPC & Typed Client SDKs)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch4.r30_f16_router import API_V2_R30_F16_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch4.r30_f16_sdk_grants import (
    EVENT_TYPE,
    F16_RATE_LIMITER,
    FROZEN_V1_0_SCHEMA,
    FROZEN_V1_0_SHA256,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f16_sdk_grants import (  # noqa: F401
    RjGammaApiKeyGrantF16,
    RjGammaSdkArtifactF16,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/frozen-v1-0-openapi-grpc-typed-client-sdks"


@pytest.fixture()
def f16_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f16-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f16-auth-secret-0123456789abcdef")
    F16_RATE_LIMITER.reset()

    db_path = tmp_path / "f16_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F16_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(actor_id=f"usr_{tenant_id}_{role}", tenant_id=tenant_id, roles=[role])
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f16_auth_and_rbac_fail_closed(f16_client: TestClient) -> None:
    res = f16_client.post(BASE_URL, json={"sdk_language": "typescript"})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer = f16_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="i1"),
        json={"sdk_language": "typescript"},
    )
    assert viewer.status_code == 403


def test_f16_codegen_idempotency_and_schema_freeze_lock(f16_client: TestClient) -> None:
    assert (
        f16_client.post(
            BASE_URL,
            headers=_auth_headers("tenant-a", role="editor"),
            json={"sdk_language": "typescript"},
        ).status_code
        == 400
    )

    payload = {
        "sdk_language": "typescript",
        "contract_version": "v1.0",
        "key_label": "batch4-release",
        "scopes": ["decks:read", "exports:read"],
        "target_languages": ["typescript", "python", "go", "rust"],
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f16-001")
    created = f16_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    assert float(created.headers["x-auth-validation-ms"]) >= 0.0

    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["frozen_schema_sha256"] == FROZEN_V1_0_SHA256
    assert body["schema_sha256"] == FROZEN_V1_0_SHA256
    assert body["sla_within_15ms"] is True
    assert body["checksum_valid"] is True
    assert len(body["key_digest"]["token_sha256"]) == 64
    assert len(body["key_digest"]["token_hmac_sha256"]) == 64
    assert {art["language"] for art in body["artifacts"]} == {"typescript", "python", "go", "rust"}

    replay = f16_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f16_client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "key_label": "different-label"},
    )
    assert conflict.status_code == 409

    mutated_schema = dict(FROZEN_V1_0_SCHEMA)
    mutated_schema["/v2/presentations.version"] = "string"
    breaking = f16_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f16-break"),
        json={**payload, "candidate_schema": mutated_schema},
    )
    assert breaking.status_code == 409
    assert breaking.json()["code"] == "R30_FROZEN_SCHEMA_MUTATION"

    additive_schema = {**FROZEN_V1_0_SCHEMA, "/v2/presentations.tags": "array"}
    additive = f16_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f16-add"),
        json={**payload, "candidate_schema": additive_schema},
    )
    assert additive.status_code == 201


def test_f16_lifecycle_idor_optimistic_lock_sse_and_degraded(f16_client: TestClient) -> None:
    created = f16_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f16-life"),
        json={"sdk_language": "python", "key_label": "lifecycle-key"},
    )
    assert created.status_code == 201
    grant_id = created.json()["grant_id"]
    orig_sha = created.json()["key_digest"]["token_sha256"]

    assert (
        f16_client.get(
            f"{BASE_URL}/{grant_id}",
            headers=_auth_headers("tenant-b", role="viewer"),
        ).status_code
        == 404
    )
    assert (
        f16_client.patch(
            f"{BASE_URL}/{grant_id}",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 99, "status": "ROTATED"},
        ).status_code
        == 409
    )

    mutated_schema = {
        k: v for k, v in FROZEN_V1_0_SCHEMA.items() if k != "/v2/exports.format"
    }
    assert (
        f16_client.patch(
            f"{BASE_URL}/{grant_id}",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 1, "candidate_schema": mutated_schema},
        ).status_code
        == 409
    )

    rotated = f16_client.patch(
        f"{BASE_URL}/{grant_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "status": "ROTATED"},
    )
    assert rotated.status_code == 200
    assert rotated.json()["version"] == 2
    assert rotated.json()["status"] == "ROTATED"
    assert rotated.json()["key_digest"]["token_sha256"] != orig_sha
    assert rotated.json()["checksum_valid"] is True

    sse = f16_client.get(
        f"{BASE_URL}/{grant_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert EVENT_TYPE in sse.text

    degraded = f16_client.post(
        BASE_URL,
        headers={
            **_auth_headers("tenant-a", role="editor", idem="idem-f16-deg"),
            "X-Simulate-SDK-Degradation": "true",
        },
        json={"sdk_language": "go", "target_languages": ["go", "rust"]},
    )
    assert degraded.status_code == 201
    assert degraded.json()["status"] == "DEGRADED_FALLBACK"
    assert len(degraded.json()["artifacts"]) == 1

    assert (
        f16_client.delete(
            f"{BASE_URL}/{grant_id}",
            headers=_auth_headers("tenant-a", role="editor"),
        ).status_code
        == 403
    )
    deleted = f16_client.delete(
        f"{BASE_URL}/{grant_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.json()["artifacts_audit_preserved"] is True

    F16_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f16_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={"sdk_language": "rust"},
    )
    assert rl.status_code == 429
