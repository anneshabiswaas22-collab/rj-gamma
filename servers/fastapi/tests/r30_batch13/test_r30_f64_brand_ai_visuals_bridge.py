"""Automated positive and negative regression tests for R30-F64 Brand AI Visuals Bridge."""

from __future__ import annotations

import asyncio

import models.sql.r30_f64_brand_ai_visuals_bridge  # noqa: F401
import pytest
from api.v2.r30_batch13.r30_f64_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch13 import r30_f64_brand_ai_visuals_bridge as f64_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f64_brand_ai_visuals_bridge import C2paVisualAssetF64
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select


@pytest.fixture()
def client_and_factory(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f64_test.db'}"
    engine = create_async_engine(db_url)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(router)

    async def _override_session():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override_session

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())
    f64_mod.BREAKER._failures.clear()
    f64_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc, session_factory
    asyncio.run(engine.dispose())


@pytest.fixture()
def client(client_and_factory):
    return client_and_factory[0]


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def _sample_payload(**overrides) -> dict:
    payload = {
        "deck_id": "deck-brand-r17",
        "slide_index": 3,
        "brand_kit_id": "bk-atelier-primary",
        "palette_hex": ["#112233", "#445566", "#FF8800"],
        "style_lora_ref": "lora://atelier-editorial/v3",
        "art_director_prompt": "Minimalist geometric keynote hero visual with warm accent",
        "aspect_ratio": "16:9",
        "asset_formats": ["svg", "png"],
    }
    payload.update(overrides)
    return payload


def test_f64_auth_and_rbac_enforcement(client: TestClient):
    assert client.get(PRIMARY_PREFIX).status_code == 401
    assert client.get(ALIAS_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f64"),
        json=_sample_payload(),
    )
    assert res_forbidden.status_code == 403


def test_f64_crud_alias_idempotency_tenant_isolation_lock_and_cascade(client_and_factory):
    client, session_factory = client_and_factory
    payload = _sample_payload()

    res1 = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f64-1"),
        json=payload,
    )
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["hmac_valid"] is True
    assert len(body["c2pa_manifest_sha256"]) == 64
    assert body["cloudevent"]["type"] == f64_mod.EVENT_TYPE
    assert len(body["assets"]) == 2
    svg_asset = next(a for a in body["assets"] if a["asset_format"] == "svg")
    assert "#112233" in svg_asset["preview_svg"]
    assert svg_asset["palette_compliance_score"] == 1.0
    item_id = body["id"]

    # Idempotency replay returns 200 with identical id
    res_dup = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-f64-1"),
        json=payload,
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # Alias route read & list parity
    res_alias_get = client.get(
        f"{ALIAS_PREFIX}/{item_id}",
        headers=_headers("tenant-a", role="viewer"),
    )
    assert res_alias_get.status_code == 200
    assert res_alias_get.headers.get("Cache-Control") == "no-store"
    assert res_alias_get.json()["id"] == item_id

    res_alias_list = client.get(ALIAS_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_alias_list.status_code == 200
    assert res_alias_list.json()["count"] == 1

    # Tenant isolation
    assert (
        client.get(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-b", role="viewer"),
        ).status_code
        == 404
    )

    # Optimistic locking conflict
    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "approved"},
        ).status_code
        == 409
    )

    # Valid update increments version and preserves valid HMAC
    res_ok = client.patch(
        f"{ALIAS_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "status": "approved"},
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["version"] == 2
    assert res_ok.json()["hmac_valid"] is True

    # Cascading delete removes job and child C2PA assets
    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.json()["cascade_deleted_assets"] is True

    async def _count_child_assets() -> int:
        async with session_factory() as s:
            rows = (
                await s.execute(
                    select(C2paVisualAssetF64).where(C2paVisualAssetF64.visual_job_id == item_id)
                )
            ).scalars().all()
            return len(rows)

    assert asyncio.run(_count_child_assets()) == 0


def test_f64_invalid_hex_palette_and_dag_cycle_rejected(client: TestClient):
    res_hex = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-bad-hex-64"),
        json=_sample_payload(palette_hex=["#112233", "not-a-hex"]),
    )
    assert res_hex.status_code == 400

    res_short_hex = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-short-hex-64"),
        json=_sample_payload(palette_hex=["#FFF"]),
    )
    assert res_short_hex.status_code == 400

    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-64"),
        json=_sample_payload(
            dependency_nodes=["bg", "fg"],
            dependency_edges=[["bg", "fg"], ["fg", "bg"]],
        ),
    )
    assert res_cyc.status_code == 400


def test_f64_hmac_tamper_detection_and_production_fail_closed(monkeypatch):
    digest = f64_mod.compute_provenance_hmac("t1", "idem-1", "synthesized", "a" * 64)
    assert f64_mod.verify_provenance_hmac("t1", "idem-1", "synthesized", "a" * 64, digest) is True
    assert f64_mod.verify_provenance_hmac("t1", "idem-1", "approved", "a" * 64, digest) is False

    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.delenv("RJ_GAMMA_F64_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    with pytest.raises(Exception) as exc_info:
        f64_mod.compute_provenance_hmac("t1", "idem-1", "synthesized", "a" * 64)
    assert getattr(exc_info.value, "status_code", None) == 500


def test_f64_circuit_breaker_rate_limit_and_sse(client: TestClient, monkeypatch):
    for prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
        res_sse = client.get(f"{prefix}/events", headers=_headers("tenant-a", role="viewer"))
        assert res_sse.status_code == 200
        assert "text/event-stream" in res_sse.headers["content-type"]
        assert res_sse.headers.get("Cache-Control") == "no-store"

    # Circuit breaker opens at 5 failures within 30s -> 503
    for _ in range(5):
        f64_mod.BREAKER.record_failure("tenant-cb-64")
    res_cb = client.get(PRIMARY_PREFIX, headers=_headers("tenant-cb-64", role="viewer"))
    assert res_cb.status_code == 503

    # Adaptive token-bucket rate limiter -> 429
    monkeypatch.setattr(f64_mod.LIMITER, "capacity", 4.0)
    monkeypatch.setattr(f64_mod.LIMITER, "refill_per_sec", 0.01)
    f64_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-64", role="viewer")).status_code
        for _ in range(6)
    ]
    assert 429 in codes
