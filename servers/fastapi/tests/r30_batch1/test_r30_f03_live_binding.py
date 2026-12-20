"""Comprehensive positive and negative pytest suite for Feature R30-F03."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from api.v2.r30_batch1.r30_f03_router import API_V2_R30_F03_ROUTER, SSE_EVENT_TYPE
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch1.r30_f03_live_binding import (
    clear_degraded_tenants,
    clear_snapshot_cache,
    disable_tenant_degraded_mode,
    enable_tenant_degraded_mode,
    ensure_f03_tables,
    verify_audit_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BASE_URL = "/rj_gamma/live-r37-sql-chart-kpi-data-binding"


def _auth_headers(
    *,
    tenant_id: str,
    roles: list[str],
    actor_id: str = "actor_1",
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=actor_id,
        tenant_id=tenant_id,
        roles=roles,
    )
    headers = {"Authorization": f"Bearer {token}"}
    if extra:
        headers.update(extra)
    return headers


def _sample_create_payload(
    *,
    query_name: str = "quarterly_revenue_kpi",
    sql: str = "SELECT quarter, SUM(revenue) AS total_rev FROM sales GROUP BY quarter",
    chart_type: str = "bar",
    kpi_metric: str = "total_rev",
) -> dict[str, object]:
    return {
        "spec": {
            "query_name": query_name,
            "sql": sql,
            "chart_type": chart_type,
            "kpi_metric": kpi_metric,
            "refresh_interval_seconds": 30,
            "parameters": {"region": "apac"},
        },
        "correlation_id": "corr_f03_test",
    }


@pytest.fixture()
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    clear_degraded_tenants()
    clear_snapshot_cache()

    db_path = tmp_path / "r30_f03_live_binding.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        await ensure_f03_tables(engine)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(lifespan=_lifespan)
    app.include_router(API_V2_R30_F03_ROUTER)

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as test_client:
        yield test_client

    clear_degraded_tenants()
    clear_snapshot_cache()


def test_create_idempotent_replay_and_hmac_audit_chain(client: TestClient) -> None:
    headers = _auth_headers(
        tenant_id="tenant_a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-create-001"},
    )
    payload = _sample_create_payload()

    create_resp = client.post(BASE_URL, json=payload, headers=headers)
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["tenant_id"] == "tenant_a"
    assert created["version"] == 1
    assert created["lamport_clock"] == 1
    assert created["latency_ms"] >= 0.0
    assert created["degraded_fallback_used"] is False

    # Real HMAC-SHA256 verification against GENESIS link
    assert verify_audit_checksum(
        expected_checksum=created["audit_checksum"],
        prev_checksum="GENESIS",
        tenant_id="tenant_a",
        binding_id=created["id"],
        version=1,
        lamport_clock=1,
        payload_hash=created["payload_hash"],
    )

    # Idempotent replay returns 200 with the exact same binding id
    replay_resp = client.post(BASE_URL, json=payload, headers=headers)
    assert replay_resp.status_code == 200
    assert replay_resp.json()["id"] == created["id"]


def test_delta_lamport_reconciliation_compaction_and_sse_stream(client: TestClient) -> None:
    editor_headers = _auth_headers(
        tenant_id="tenant_a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-delta-001"},
    )
    viewer_headers = _auth_headers(tenant_id="tenant_a", roles=["viewer"])

    created = client.post(
        BASE_URL,
        json=_sample_create_payload(),
        headers=editor_headers,
    ).json()
    binding_id = created["id"]
    checksum_v1 = created["audit_checksum"]

    # Apply newer Lamport clock delta (L=10)
    patch_1 = client.patch(
        f"{BASE_URL}/{binding_id}/delta",
        json={"expected_version": 1, "lamport_clock": 10, "delta": {"revenue": 500, "tier": "gold"}},
        headers=editor_headers,
    )
    assert patch_1.status_code == 200
    body_v2 = patch_1.json()
    assert body_v2["version"] == 2
    assert body_v2["lamport_clock"] == 11
    assert body_v2["state"] == {"revenue": 500, "tier": "gold"}
    assert verify_audit_checksum(
        expected_checksum=body_v2["audit_checksum"],
        prev_checksum=checksum_v1,
        tenant_id="tenant_a",
        binding_id=binding_id,
        version=2,
        lamport_clock=11,
        payload_hash=body_v2["payload_hash"],
    )

    # Apply older Lamport clock delta (L=5): 'revenue' stays 500, new key 'currency' is merged
    patch_2 = client.patch(
        f"{BASE_URL}/{binding_id}/delta",
        json={
            "expected_version": 2,
            "lamport_clock": 5,
            "delta": {"revenue": 100, "currency": "USD"},
        },
        headers=editor_headers,
    )
    assert patch_2.status_code == 200
    body_v3 = patch_2.json()
    assert body_v3["version"] == 3
    assert body_v3["state"]["revenue"] == 500
    assert body_v3["state"]["currency"] == "USD"

    # Compact delta snapshots deterministically
    compact_resp = client.post(f"{BASE_URL}/{binding_id}/compact", headers=editor_headers)
    assert compact_resp.status_code == 200
    compacted = compact_resp.json()
    assert compacted["version"] == 4
    assert compacted["compacted_deltas"] == 2
    assert compacted["state"]["revenue"] == 500
    assert compacted["state"]["currency"] == "USD"

    # SSE stream emits the required CloudEvent type
    stream_resp = client.get(f"{BASE_URL}/{binding_id}/stream", headers=viewer_headers)
    assert stream_resp.status_code == 200
    assert stream_resp.headers["content-type"].startswith("text/event-stream")
    assert f"event: {SSE_EVENT_TYPE}" in stream_resp.text
    assert binding_id in stream_resp.text


def test_per_tenant_degraded_fallback_isolation(client: TestClient) -> None:
    headers_a = _auth_headers(
        tenant_id="tenant_a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-deg-a"},
    )
    headers_b = _auth_headers(
        tenant_id="tenant_b",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-deg-b"},
    )
    binding_a = client.post(BASE_URL, json=_sample_create_payload(), headers=headers_a).json()
    binding_b = client.post(
        BASE_URL,
        json=_sample_create_payload(query_name="tenant_b_kpi"),
        headers=headers_b,
    ).json()

    enable_tenant_degraded_mode("tenant_a")
    try:
        resp_a = client.get(f"{BASE_URL}/{binding_a['id']}", headers=headers_a)
        assert resp_a.status_code == 200
        data_a = resp_a.json()
        assert data_a["degraded_fallback_used"] is True
        assert data_a["status"] == "degraded"
        assert data_a["latency_ms"] < 500.0

        list_a = client.get(BASE_URL, headers=headers_a)
        assert list_a.status_code == 200
        assert list_a.json()["degraded_fallback_used"] is True

        # Tenant B remains completely unaffected
        resp_b = client.get(f"{BASE_URL}/{binding_b['id']}", headers=headers_b)
        assert resp_b.status_code == 200
        data_b = resp_b.json()
        assert data_b["degraded_fallback_used"] is False
        assert data_b["status"] == "active"

        list_b = client.get(BASE_URL, headers=headers_b)
        assert list_b.status_code == 200
        assert list_b.json()["degraded_fallback_used"] is False
    finally:
        disable_tenant_degraded_mode("tenant_a")


def test_negative_auth_spoofed_headers_and_rbac(client: TestClient) -> None:
    # 401 on spoofed identity/role headers without a real signed Bearer token
    spoofed = {
        "x-tenant-id": "tenant_a",
        "x-actor-id": "spoofed_admin",
        "x-actor-roles": "admin,owner",
        "x-actor-permissions": "all",
        "Idempotency-Key": "idem-spoof",
    }
    assert client.get(BASE_URL, headers=spoofed).status_code == 401
    assert (
        client.post(BASE_URL, json=_sample_create_payload(), headers=spoofed).status_code == 401
    )

    # 403 on x-tenant-id header mismatch
    mismatch_headers = _auth_headers(
        tenant_id="tenant_a",
        roles=["editor"],
        extra={"x-tenant-id": "tenant_b", "Idempotency-Key": "idem-mismatch"},
    )
    assert client.get(BASE_URL, headers=mismatch_headers).status_code == 403

    # 403 on viewer attempting write operations
    viewer_headers = _auth_headers(
        tenant_id="tenant_a",
        roles=["viewer"],
        extra={"Idempotency-Key": "idem-viewer-write"},
    )
    assert (
        client.post(BASE_URL, json=_sample_create_payload(), headers=viewer_headers).status_code
        == 403
    )

    # Create binding as editor, then verify editor cannot DELETE (admin-only)
    editor_headers = _auth_headers(
        tenant_id="tenant_a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-rbac-create"},
    )
    binding = client.post(BASE_URL, json=_sample_create_payload(), headers=editor_headers).json()
    binding_id = binding["id"]

    assert (
        client.patch(
            f"{BASE_URL}/{binding_id}/delta",
            json={"expected_version": 1, "lamport_clock": 2, "delta": {"x": 1}},
            headers=viewer_headers,
        ).status_code
        == 403
    )
    assert client.delete(f"{BASE_URL}/{binding_id}", headers=editor_headers).status_code == 403

    # 403 on cross-tenant access (Tenant B attempting to read/patch/delete Tenant A's binding)
    tenant_b_admin = _auth_headers(tenant_id="tenant_b", roles=["admin"])
    assert client.get(f"{BASE_URL}/{binding_id}", headers=tenant_b_admin).status_code == 403
    assert (
        client.patch(
            f"{BASE_URL}/{binding_id}/delta",
            json={"expected_version": 1, "lamport_clock": 2, "delta": {"x": 1}},
            headers=tenant_b_admin,
        ).status_code
        == 403
    )
    assert client.delete(f"{BASE_URL}/{binding_id}", headers=tenant_b_admin).status_code == 403


@pytest.mark.parametrize(
    "malicious_sql",
    [
        "DROP TABLE users",
        "DELETE FROM sales WHERE 1=1",
        "SELECT * FROM sales; DROP TABLE sales",
        "INSERT INTO sales VALUES (1, 2)",
        "UPDATE sales SET revenue = 0",
        "ALTER TABLE sales ADD COLUMN hacked TEXT",
        "TRUNCATE TABLE sales",
        "EXEC sp_executesql N'SELECT 1'",
    ],
)
def test_negative_sql_injection_rejected(client: TestClient, malicious_sql: str) -> None:
    headers = _auth_headers(
        tenant_id="tenant_a",
        roles=["editor"],
        extra={"Idempotency-Key": f"idem-sqli-{abs(hash(malicious_sql))}"},
    )
    resp = client.post(
        BASE_URL,
        json=_sample_create_payload(sql=malicious_sql),
        headers=headers,
    )
    assert resp.status_code in (400, 422)


def test_negative_idempotency_conflict_and_stale_version_conflict(client: TestClient) -> None:
    headers = _auth_headers(
        tenant_id="tenant_a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-conflict-001"},
    )
    first = client.post(BASE_URL, json=_sample_create_payload(), headers=headers)
    assert first.status_code == 201
    binding_id = first.json()["id"]

    # Same Idempotency-Key with different payload -> 409
    conflict = client.post(
        BASE_URL,
        json=_sample_create_payload(query_name="different_query_name"),
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "R30_IDEMPOTENCY_CONFLICT"

    # Apply valid delta to move version 1 -> 2
    ok_patch = client.patch(
        f"{BASE_URL}/{binding_id}/delta",
        json={"expected_version": 1, "lamport_clock": 2, "delta": {"kpi": 42}},
        headers=headers,
    )
    assert ok_patch.status_code == 200

    # Stale expected_version=1 -> 409 R30_VERSION_CONFLICT
    stale_patch = client.patch(
        f"{BASE_URL}/{binding_id}/delta",
        json={"expected_version": 1, "lamport_clock": 3, "delta": {"kpi": 99}},
        headers=headers,
    )
    assert stale_patch.status_code == 409
    assert stale_patch.json()["code"] == "R30_VERSION_CONFLICT"


def test_cascading_delete_prevents_resurrection(client: TestClient) -> None:
    editor_headers = _auth_headers(
        tenant_id="tenant_a",
        roles=["editor"],
        extra={"Idempotency-Key": "idem-delete-001"},
    )
    admin_headers = _auth_headers(tenant_id="tenant_a", roles=["admin"])

    binding = client.post(BASE_URL, json=_sample_create_payload(), headers=editor_headers).json()
    binding_id = binding["id"]

    # Record two delta snapshots before delete
    patch_1 = client.patch(
        f"{BASE_URL}/{binding_id}/delta",
        json={"expected_version": 1, "lamport_clock": 2, "delta": {"mrr": 1000}},
        headers=editor_headers,
    )
    assert patch_1.status_code == 200
    patch_2 = client.patch(
        f"{BASE_URL}/{binding_id}/delta",
        json={"expected_version": 2, "lamport_clock": 3, "delta": {"mrr": 1200}},
        headers=editor_headers,
    )
    assert patch_2.status_code == 200

    # Admin cascading delete purges both binding state and all delta snapshots
    delete_resp = client.delete(f"{BASE_URL}/{binding_id}", headers=admin_headers)
    assert delete_resp.status_code == 200
    delete_body = delete_resp.json()
    assert delete_body["deleted"] is True
    assert delete_body["deltas_purged"] == 2

    # Confirm non-resurrection on GET, list, compact, and degraded-mode fallback
    assert client.get(f"{BASE_URL}/{binding_id}", headers=admin_headers).status_code == 404
    assert (
        client.post(f"{BASE_URL}/{binding_id}/compact", headers=admin_headers).status_code == 404
    )
    list_after = client.get(BASE_URL, headers=admin_headers).json()
    assert all(item["id"] != binding_id for item in list_after["items"])

    enable_tenant_degraded_mode("tenant_a")
    try:
        assert client.get(f"{BASE_URL}/{binding_id}", headers=admin_headers).status_code == 404
        degraded_list = client.get(BASE_URL, headers=admin_headers).json()
        assert all(item["id"] != binding_id for item in degraded_list["items"])
    finally:
        disable_tenant_degraded_mode("tenant_a")
