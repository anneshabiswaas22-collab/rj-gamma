"""Automated positive and negative regression tests for R30-F79 Open-Weight Model Routing."""

from __future__ import annotations

import asyncio

import models.sql.r30_f79_open_weight_model_routing  # noqa: F401
import pytest
from api.v2.r30_batch16.r30_f79_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch16 import r30_f79_open_weight_model_routing as f79_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f79.db"
    engine = create_async_engine(db_url, echo=False)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())
    app = FastAPI()
    app.include_router(router)

    async def _override_session():
        async with session_factory() as sess:
            yield sess

    app.dependency_overrides[get_async_session] = _override_session
    f79_mod.BREAKER._failures.clear()
    f79_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(tenant: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(tenant_id=tenant, actor_id="actor-1", roles=[role])
    hdrs = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
    if idem:
        hdrs["Idempotency-Key"] = idem
    return hdrs


def _sample_payload() -> dict:
    return {
        "route_name": "Primary Qwen Coder Route",
        "model_id": "Qwen/Qwen2.5-Coder-32B-Instruct",
        "license_spdx": "Apache-2.0",
        "endpoint_url": "https://inference.example.com/v1/chat/completions",
        "max_vram_gb": 64.0,
        "cost_per_1m_tokens_usd": 0.45,
        "dependency_nodes": ["license_check", "ssrf_check", "route_publish"],
        "dependency_edges": [["license_check", "ssrf_check"], ["ssrf_check", "route_publish"]],
    }


def test_r30_f79_crud_idempotency_optimistic_lock_isolation_and_cascade(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer"))
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f79-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["commercial_safe"] is True
    assert body["signature_valid"] is True
    assert body["status"] == "active"
    assert len(body["license_audits"]) == 1
    assert body["license_audits"][0]["decision"] == "approved"
    assert body["cloudevent"]["specversion"] == "1.0"
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f79-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(tenant="tenant-b", role="viewer"))
    assert cross_tenant.status_code == 404

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "status": "quarantined"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "status": "quarantined"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["status"] == "quarantined"
    assert updated.json()["signature_valid"] is True

    sse = client.get(f"{ALIAS_PREFIX}/events", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "open_weight_model_routing" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_delete = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert after_delete.status_code == 404


def test_r30_f79_license_ssrf_cycle_and_resilience_controls(client: TestClient) -> None:
    non_commercial = _sample_payload()
    non_commercial["license_spdx"] = "CC-BY-NC-4.0"
    assert (
        client.post(PRIMARY_PREFIX, json=non_commercial, headers=_headers(idem="f79-nc")).status_code == 400
    )

    restricted = _sample_payload()
    restricted["license_spdx"] = "NonCommercial"
    assert (
        client.post(PRIMARY_PREFIX, json=restricted, headers=_headers(idem="f79-nc2")).status_code == 400
    )

    for idx, bad_url in enumerate(
        [
            "http://inference.example.com/v1",
            "https://169.254.169.254/latest/meta-data/",
            "https://127.0.0.1:8000/v1",
            "https://localhost/v1",
            "https://10.0.0.5/v1",
            "https://192.168.1.10/v1",
        ]
    ):
        ssrf_payload = _sample_payload()
        ssrf_payload["endpoint_url"] = bad_url
        assert (
            client.post(PRIMARY_PREFIX, json=ssrf_payload, headers=_headers(idem=f"f79-ssrf-{idx}")).status_code
            == 400
        )

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["license_check", "ssrf_check"], ["ssrf_check", "license_check"]]
    assert client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f79-cycle")).status_code == 400

    for _ in range(5):
        f79_mod.BREAKER.record_failure("tenant-cb")
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")).status_code == 503

    f79_mod.LIMITER._state["tenant-rl"] = (0.0, f79_mod.time.monotonic())
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")).status_code == 429
