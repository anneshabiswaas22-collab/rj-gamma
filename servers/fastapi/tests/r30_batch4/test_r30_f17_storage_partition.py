"""Comprehensive positive & negative regression tests for R30-F17 (Postgres/Object-Store Partitioning & Backup)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch4.r30_f17_router import API_V2_R30_F17_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch4.r30_f17_storage_partition import (
    EVENT_TYPE,
    F17_RATE_LIMITER,
    SCHEMA_VERSION,
    compute_tenant_shard,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f17_storage_partition import (  # noqa: F401
    RjGammaStorageBackupF17,
    RjGammaStoragePartitionCatalogF17,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/postgres-object-store-partitioning-backup"


@pytest.fixture()
def f17_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f17-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f17-auth-secret-0123456789abcdef")
    F17_RATE_LIMITER.reset()

    db_path = tmp_path / "f17_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F17_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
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


def test_f17_auth_and_rbac_fail_closed(f17_client: TestClient) -> None:
    payload = {
        "table_name": "decks_events",
        "shard_count": 16,
        "range_start": "2026-01",
        "range_end": "2026-03",
    }
    res = f17_client.post(BASE_URL, json=payload)
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer = f17_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="i1"),
        json=payload,
    )
    assert viewer.status_code == 403


def test_f17_partition_plan_validation_and_idempotency(f17_client: TestClient) -> None:
    assert (
        f17_client.post(
            BASE_URL,
            headers=_auth_headers("tenant-a", role="editor"),
            json={
                "table_name": "decks_events",
                "shard_count": 16,
                "range_start": "2026-01",
                "range_end": "2026-03",
            },
        ).status_code
        == 400
    )

    reversed_range = f17_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-bad-range"),
        json={
            "table_name": "decks_events",
            "shard_count": 16,
            "range_start": "2026-06",
            "range_end": "2026-01",
        },
    )
    assert reversed_range.status_code == 422

    bad_format = f17_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-bad-fmt"),
        json={
            "table_name": "decks_events",
            "shard_count": 16,
            "range_start": "2026-13",
            "range_end": "2026-12",
        },
    )
    assert bad_format.status_code == 422

    payload = {
        "table_name": "rj_gamma_decks",
        "shard_count": 16,
        "range_start": "2026-01",
        "range_end": "2026-04",
        "object_store_bucket": "atelier-prod-backups",
        "retention_days": 90,
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f17-001")
    created = f17_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    body = created.json()
    expected_shard, expected_hash = compute_tenant_shard("tenant-a", 16)
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["shard_index"] == expected_shard
    assert body["tenant_hash_sha256"] == expected_hash
    assert body["month_count"] == 4
    assert body["sla_within_90ms"] is True
    assert body["checksum_valid"] is True
    assert body["cloudevent"]["type"] == EVENT_TYPE

    replay = f17_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = f17_client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "shard_count": 32},
    )
    assert conflict.status_code == 409


def test_f17_backup_lifecycle_idor_lock_sse_and_degraded(f17_client: TestClient) -> None:
    created = f17_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f17-life"),
        json={
            "table_name": "rj_gamma_audit",
            "shard_count": 8,
            "range_start": "2026-01",
            "range_end": "2026-03",
        },
    )
    assert created.status_code == 201
    catalog_id = created.json()["catalog_id"]

    assert (
        f17_client.get(
            f"{BASE_URL}/{catalog_id}",
            headers=_auth_headers("tenant-b", role="viewer"),
        ).status_code
        == 404
    )
    assert (
        f17_client.post(
            f"{BASE_URL}/{catalog_id}/backup",
            headers=_auth_headers("tenant-b", role="editor"),
            json={"size_bytes": 1024},
        ).status_code
        == 404
    )
    assert (
        f17_client.patch(
            f"{BASE_URL}/{catalog_id}",
            headers=_auth_headers("tenant-a", role="editor"),
            json={"expected_version": 99, "status": "FROZEN"},
        ).status_code
        == 409
    )

    patched = f17_client.patch(
        f"{BASE_URL}/{catalog_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "status": "FROZEN", "range_end": "2026-06"},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["month_count"] == 6
    assert patched.json()["checksum_valid"] is True

    backup = f17_client.post(
        f"{BASE_URL}/{catalog_id}/backup",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"size_bytes": 4096, "retention_days": 60, "payload_digest_input": "snap-v1"},
    )
    assert backup.status_code == 201
    b_body = backup.json()
    assert b_body["checksum_verified"] is True
    assert len(b_body["checksum_sha256"]) == 64

    fetched = f17_client.get(
        f"{BASE_URL}/{catalog_id}",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert fetched.status_code == 200
    assert len(fetched.json()["backups"]) == 1

    listed = f17_client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    sse = f17_client.get(
        f"{BASE_URL}/{catalog_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text

    degraded = f17_client.post(
        BASE_URL,
        headers={
            **_auth_headers("tenant-a", role="editor", idem="idem-f17-deg"),
            "X-Simulate-Storage-Degradation": "true",
        },
        json={
            "table_name": "rj_gamma_deg",
            "shard_count": 4,
            "range_start": "2026-01",
            "range_end": "2026-02",
        },
    )
    assert degraded.status_code == 201
    assert degraded.json()["status"] == "DEGRADED_FALLBACK"

    assert (
        f17_client.delete(
            f"{BASE_URL}/{catalog_id}",
            headers=_auth_headers("tenant-a", role="editor"),
        ).status_code
        == 403
    )
    deleted = f17_client.delete(
        f"{BASE_URL}/{catalog_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.json()["backups_audit_preserved"] is True

    assert (
        f17_client.get(
            f"{BASE_URL}/{catalog_id}",
            headers=_auth_headers("tenant-a", role="viewer"),
        ).status_code
        == 404
    )

    F17_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f17_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={
            "table_name": "rj_gamma_rl",
            "shard_count": 4,
            "range_start": "2026-01",
            "range_end": "2026-02",
        },
    )
    assert rl.status_code == 429
    assert "retry-after" in rl.headers
