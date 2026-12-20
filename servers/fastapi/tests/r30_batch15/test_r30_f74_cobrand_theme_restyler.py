"""Automated positive and negative regression tests for R30-F74 Co-Brand & Dark/Light Restyler."""

from __future__ import annotations

import asyncio

import models.sql.r30_f74_cobrand_theme_restyler  # noqa: F401
import pytest
from api.v2.r30_batch15.r30_f74_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch15 import r30_f74_cobrand_theme_restyler as f74_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f74.db"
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
    f74_mod.BREAKER._failures.clear()
    f74_mod.LIMITER._state.clear()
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
        "deck_id": "deck-q4-pitch",
        "prospect_name": "Northwind Corp",
        "theme_mode": "dark",
        "prospect_accent_hex": "#10b981",
        "prospect_logo_url": "https://cdn.northwind.example.com/logo.svg",
        "master_lock_respected": True,
        "dependency_nodes": ["master_lock", "theme_tokens", "accent_swap"],
        "dependency_edges": [["master_lock", "theme_tokens"], ["theme_tokens", "accent_swap"]],
    }


def test_r30_f74_crud_idempotency_optimistic_lock_and_isolation(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer"))
    assert viewer_write.status_code == 403
    assert viewer_write.headers.get("cache-control") == "no-store"

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f74-idem-001"),
    )
    assert create_resp.status_code == 201
    assert create_resp.headers.get("cache-control") == "no-store"
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["prospect_accent_hex"] == "#10B981"
    assert body["master_lock_respected"] is True
    assert body["swap_count"] == 9
    assert len(body["swaps"]) == 9
    assert any(s["locked_preserved"] for s in body["swaps"])
    assert body["cloudevent"]["specversion"] == "1.0"
    assert body["cloudevent"]["type"] == f74_mod.EVENT_TYPE
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f74-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    fetched = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert fetched.status_code == 200
    assert fetched.json()["id"] == item_id

    cross_tenant = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(tenant="tenant-b", role="viewer"))
    assert cross_tenant.status_code == 404

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "theme_mode": "light"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "theme_mode": "light", "status": "preview"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["theme_mode"] == "light"
    assert updated.json()["status"] == "preview"
    assert any(s["token_name"] == "color.surface.canvas" and s["swapped_value"] == "#FFFFFF" for s in updated.json()["swaps"])

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert "cobrand_theme_restyler" in sse.text

    events_alias = client.get(f"{PRIMARY_PREFIX}/events", headers=_headers(role="viewer"))
    assert events_alias.status_code == 200
    assert "cobrand_theme_restyler" in events_alias.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_delete = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert after_delete.status_code == 404


def test_r30_f74_validation_ssrf_lock_cycle_and_resilience(client: TestClient) -> None:
    bad_hex = _sample_payload()
    bad_hex["prospect_accent_hex"] = "#GGGGGG"
    assert client.post(PRIMARY_PREFIX, json=bad_hex, headers=_headers(idem="f74-hex")).status_code == 400

    unlocked = _sample_payload()
    unlocked["master_lock_respected"] = False
    assert client.post(PRIMARY_PREFIX, json=unlocked, headers=_headers(idem="f74-lock")).status_code == 400

    ssrf_ip = _sample_payload()
    ssrf_ip["prospect_logo_url"] = "http://169.254.169.254/latest/meta-data"
    assert client.post(PRIMARY_PREFIX, json=ssrf_ip, headers=_headers(idem="f74-ssrf-ip")).status_code == 400

    ssrf_local = _sample_payload()
    ssrf_local["prospect_logo_url"] = "http://localhost:8080/logo.png"
    assert client.post(PRIMARY_PREFIX, json=ssrf_local, headers=_headers(idem="f74-ssrf-local")).status_code == 400

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["master_lock", "theme_tokens"], ["theme_tokens", "master_lock"]]
    assert client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f74-cycle")).status_code == 400

    for _ in range(5):
        f74_mod.BREAKER.record_failure("tenant-cb")
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")).status_code == 503

    f74_mod.LIMITER._state["tenant-rl"] = (0.0, f74_mod.time.monotonic())
    assert client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")).status_code == 429


def test_r30_f74_prod_secret_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RJ_GAMMA_F74_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    with pytest.raises(Exception) as exc_info:
        f74_mod.compute_hmac_checksum("t1", "idem-1", "applied", "abc")
    assert getattr(exc_info.value, "status_code", None) == 500
