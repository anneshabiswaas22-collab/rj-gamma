"""Positive and negative regression tests for R30-F01 (Brand-Locked Slide Theme & Master Kit)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

from api.v2.r30_batch1.r30_f01_router import _F01_SERVICE, API_V2_R30_F01_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch1.r30_f01_brand_locked import verify_hmac_audit_checksum
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE = "/api/v2/rj_gamma/brand-locked-slide-theme-master-kit"


def _make_client(tmp_path) -> TestClient:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f01.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F01_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override
    return TestClient(app)


def _valid_spec(**overrides):
    base = {
        "kit_name": "Meridian Executive Kit",
        "brand_id": "brand-meridian",
        "palette": [
            {"name": "bg", "hex_value": "#FFFFFF", "role": "background", "locked": True},
            {"name": "fg", "hex_value": "#0F172A", "role": "text_primary", "locked": True},
        ],
        "heading_font": "Source Serif 4",
        "body_font": "Inter",
        "wcag_level": "AAA",
        "assets": [
            {
                "asset_id": "logo-1",
                "asset_url": "https://cdn.example.com/logo.svg",
                "zone": "top_left",
            }
        ],
        "deck_ast": [
            {"node_id": "deck", "node_type": "deck", "children": ["s1"]},
            {"node_id": "s1", "node_type": "slide", "children": []},
        ],
    }
    base.update(overrides)
    return base


def test_f01_positive_lifecycle_hmac_sse_and_idempotency(tmp_path) -> None:
    client = _make_client(tmp_path)
    tok = issue_signed_bearer_token(actor_id="u1", tenant_id="tenant-a", roles=["admin"])
    hdrs = {"Authorization": f"Bearer {tok}", "Idempotency-Key": "idem-f01-1"}

    r1 = client.post(BASE, json={"spec": _valid_spec(), "target_status": "COMPILED"}, headers=hdrs)
    assert r1.status_code == 201, r1.text
    body = r1.json()
    assert body["status"] == "COMPILED"
    assert body["version"] == 1
    assert verify_hmac_audit_checksum(
        expected_checksum=body["audit_checksum"],
        previous_checksum="0" * 64,
        tenant_id="tenant-a",
        idempotency_key="idem-f01-1",
        status="COMPILED",
        payload={"spec": body["spec"], "manifest": body["manifest"]},
    )

    # Exact replay returns 200
    r2 = client.post(BASE, json={"spec": _valid_spec(), "target_status": "COMPILED"}, headers=hdrs)
    assert r2.status_code == 200
    assert r2.json()["resource_id"] == body["resource_id"]

    # Optimistic transition to LOCKED
    r_tr = client.patch(
        f"{BASE}/{body['resource_id']}/transition",
        json={"expected_version": 1, "target_status": "LOCKED"},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_tr.status_code == 200
    assert r_tr.json()["version"] == 2
    assert r_tr.json()["status"] == "LOCKED"

    # SSE stream emits chained events
    r_sse = client.get(f"{BASE}/{body['resource_id']}/stream", headers={"Authorization": f"Bearer {tok}"})
    assert r_sse.status_code == 200
    assert "com.atelier.r30.brand_locked_slide_theme_master_kit.v1" in r_sse.text


def test_f01_negative_auth_idor_cycles_ssrf_conflict_degraded_and_delete(tmp_path) -> None:
    client = _make_client(tmp_path)
    # 401 on spoofed headers
    r_spoof = client.get(BASE, headers={"x-tenant-id": "tenant-a", "x-actor-roles": "admin"})
    assert r_spoof.status_code == 401

    tok_a_viewer = issue_signed_bearer_token(actor_id="v1", tenant_id="tenant-a", roles=["viewer"])
    tok_a_admin = issue_signed_bearer_token(actor_id="a1", tenant_id="tenant-a", roles=["admin"])
    tok_b_admin = issue_signed_bearer_token(actor_id="b1", tenant_id="tenant-b", roles=["admin"])

    # 403 viewer write downgrade & header mismatch
    assert client.post(
        BASE,
        json={"spec": _valid_spec()},
        headers={"Authorization": f"Bearer {tok_a_viewer}", "Idempotency-Key": "k1"},
    ).status_code == 403
    assert client.get(
        BASE,
        headers={"Authorization": f"Bearer {tok_a_admin}", "x-tenant-id": "tenant-b"},
    ).status_code == 403

    # 400 cyclic AST DAG rejected
    cyclic_spec = _valid_spec(
        deck_ast=[
            {"node_id": "a", "node_type": "slide", "children": ["b"]},
            {"node_id": "b", "node_type": "slide", "children": ["a"]},
        ]
    )
    r_cyc = client.post(
        BASE,
        json={"spec": cyclic_spec},
        headers={"Authorization": f"Bearer {tok_a_admin}", "Idempotency-Key": "k-cyc"},
    )
    assert r_cyc.status_code == 400
    assert r_cyc.json()["code"] == "R30_AST_CYCLE_DETECTED"

    # 422 SSRF blocked
    ssrf_spec = _valid_spec(
        assets=[{"asset_id": "bad", "asset_url": "http://169.254.169.254/latest/meta-data/", "zone": "top_left"}]
    )
    r_ssrf = client.post(
        BASE,
        json={"spec": ssrf_spec},
        headers={"Authorization": f"Bearer {tok_a_admin}", "Idempotency-Key": "k-ssrf"},
    )
    assert r_ssrf.status_code == 422
    assert r_ssrf.json()["code"] == "R30_SSRF_BLOCKED"

    # Per-tenant degraded isolation: tenant A degraded does NOT affect tenant B
    _F01_SERVICE.set_tenant_degraded("tenant-a", True)
    try:
        ra = client.post(
            BASE,
            json={"spec": _valid_spec()},
            headers={"Authorization": f"Bearer {tok_a_admin}", "Idempotency-Key": "k-deg-a"},
        )
        rb = client.post(
            BASE,
            json={"spec": _valid_spec()},
            headers={"Authorization": f"Bearer {tok_b_admin}", "Idempotency-Key": "k-deg-b"},
        )
        assert ra.status_code == 201 and ra.json()["degraded_fallback_used"] is True
        assert rb.status_code == 201 and rb.json()["degraded_fallback_used"] is False
    finally:
        _F01_SERVICE.set_tenant_degraded("tenant-a", False)

    kit_id = ra.json()["resource_id"]
    # 409 stale expected_version
    assert client.patch(
        f"{BASE}/{kit_id}/transition",
        json={"expected_version": 99, "target_status": "LOCKED"},
        headers={"Authorization": f"Bearer {tok_a_admin}"},
    ).status_code == 409

    # Cross-tenant IDOR blocked (404)
    assert client.get(f"{BASE}/{kit_id}", headers={"Authorization": f"Bearer {tok_b_admin}"}).status_code == 404

    # Cascading delete prevents resurrection
    assert client.delete(f"{BASE}/{kit_id}", headers={"Authorization": f"Bearer {tok_a_admin}"}).status_code == 200
    assert client.get(f"{BASE}/{kit_id}", headers={"Authorization": f"Bearer {tok_a_admin}"}).status_code == 404


def test_f01_theme_export_contract_and_tenant_scope(tmp_path) -> None:
    client = _make_client(tmp_path)
    owner = issue_signed_bearer_token(actor_id="owner", tenant_id="export-a", roles=["admin"])
    viewer = issue_signed_bearer_token(actor_id="viewer", tenant_id="export-a", roles=["viewer"])
    other = issue_signed_bearer_token(actor_id="other", tenant_id="export-b", roles=["viewer"])
    created = client.post(
        BASE,
        json={"spec": _valid_spec(), "target_status": "COMPILED"},
        headers={"Authorization": f"Bearer {owner}", "Idempotency-Key": "export-contract"},
    )
    assert created.status_code == 201, created.text
    kit_id = created.json()["resource_id"]
    url = f"{BASE}/{kit_id}/theme-export"

    assert client.get(url).status_code == 401
    assert client.get(url, headers={"Authorization": f"Bearer {other}"}).status_code == 404
    headers = {"Authorization": f"Bearer {viewer}"}
    artifact = client.get(url, headers=headers)
    assert artifact.status_code == 200, artifact.text
    payload = artifact.json()
    assert payload["kit_id"] == kit_id
    assert payload["schema_version"] == "1.0.0"
    assert payload["tokens"]["typography"] == {"heading_font": "Source Serif 4", "body_font": "Inter"}
    assert "--rj-brand-font: Source Serif 4;" in payload["css_variables"]
    assert artifact.headers["cache-control"] == "no-store"
    assert artifact.headers["x-artifact-sha256"] == payload["sha256"]
    assert len(payload["sha256"]) == 64
    assert client.get(url, headers=headers).json() == payload
