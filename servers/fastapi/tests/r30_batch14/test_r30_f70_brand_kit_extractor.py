"""Automated positive and negative regression tests for R30-F70 Brand-Kit Auto-Extractor."""

from __future__ import annotations

import asyncio

import models.sql.r30_f70_brand_kit_extractor  # noqa: F401
import pytest
from api.v2.r30_batch14.r30_f70_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch14 import r30_f70_brand_kit_extractor as f70_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f70.db"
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
    f70_mod.BREAKER._failures.clear()
    f70_mod.LIMITER._state.clear()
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
        "brand_name": "Acme Cloud",
        "source_kind": "url",
        "source_locator": "https://acme.example.com/brand",
        "extracted_colors": ["#0F172A", "#2563EB", "#F59E0B"],
        "primary_font_family": "Plus Jakarta Sans",
        "secondary_font_family": "Inter",
        "dependency_nodes": ["url_fetch", "css_parse", "dtcg_emit"],
        "dependency_edges": [["url_fetch", "css_parse"], ["css_parse", "dtcg_emit"]],
    }


def test_r30_f70_crud_idempotency_optimistic_lock_and_isolation(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer"))
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f70-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["token_count"] == 5
    assert body["dtcg_bundle"]["color"]["primary"]["$value"] == "#0F172A"
    assert body["cloudevent"]["specversion"] == "1.0"
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f70-idem-001"),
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
        json={"expected_version": 99, "status": "approved"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "primary_font_family": "Satoshi", "status": "approved"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["status"] == "approved"

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "brand_kit_extractor" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_r30_f70_ssrf_hex_cycle_and_resilience_controls(client: TestClient) -> None:
    ssrf = _sample_payload()
    ssrf["source_locator"] = "http://169.254.169.254/latest/meta-data"
    assert client.post(PRIMARY_PREFIX, json=ssrf, headers=_headers(idem="f70-ssrf")).status_code == 400

    bad_hex = _sample_payload()
    bad_hex["extracted_colors"] = ["not-a-hex"]
    assert client.post(PRIMARY_PREFIX, json=bad_hex, headers=_headers(idem="f70-hex")).status_code == 400

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["url_fetch", "css_parse"], ["css_parse", "url_fetch"]]
    assert client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f70-cycle")).status_code == 400

    for _ in range(5):
        f70_mod.BREAKER.record_failure("tenant-cb")
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")).status_code == 503

    f70_mod.LIMITER._state["tenant-rl"] = (0.0, f70_mod.time.monotonic())
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")).status_code == 429
