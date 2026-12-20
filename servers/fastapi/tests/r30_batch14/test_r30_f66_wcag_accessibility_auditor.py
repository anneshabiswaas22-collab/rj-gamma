"""Automated positive and negative regression tests for R30-F66 WCAG 2.2 AA Slide Accessibility Auditor."""

from __future__ import annotations

import asyncio

import models.sql.r30_f66_wcag_accessibility_auditor  # noqa: F401
import pytest
from api.v2.r30_batch14.r30_f66_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch14 import r30_f66_wcag_accessibility_auditor as f66_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f66.db"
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
    f66_mod.BREAKER._failures.clear()
    f66_mod.LIMITER._state.clear()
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
        "deck_id": "deck-q4-board",
        "slide_index": 2,
        "fg_hex": "#111827",
        "bg_hex": "#FFFFFF",
        "missing_alt_count": 0,
        "reading_order_valid": True,
        "reading_order_nodes": ["heading", "body", "chart", "footer"],
        "reading_order_edges": [["heading", "body"], ["body", "chart"], ["chart", "footer"]],
    }


def test_r30_f66_crud_idempotency_optimistic_lock_and_isolation(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer"))
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f66-idem-001"),
    )
    assert create_resp.status_code == 201
    assert create_resp.headers.get("cache-control") == "no-store"
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["wcag_aa_passed"] is True
    assert body["pdf_ua2_ready"] is True
    assert body["contrast_ratio"] >= 17.0
    assert len(body["findings"]) == 3
    assert all(f["severity"] == "pass" for f in body["findings"])
    assert body["cloudevent"]["specversion"] == "1.0"
    assert body["cloudevent"]["type"] == f66_mod.EVENT_TYPE
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f66-idem-001"),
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
        json={"expected_version": 99, "fg_hex": "#777777"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={
            "expected_version": 1,
            "fg_hex": "#999999",
            "bg_hex": "#AAAAAA",
            "missing_alt_count": 2,
            "reading_order_valid": False,
            "status": "remediated",
        },
        headers=_headers(),
    )
    assert updated.status_code == 200
    upd_body = updated.json()
    assert upd_body["version"] == 2
    assert upd_body["status"] == "remediated"
    assert upd_body["wcag_aa_passed"] is False
    assert upd_body["pdf_ua2_ready"] is False
    assert upd_body["missing_alt_count"] == 2
    assert any(f["criterion"] == "1.4.3_contrast" and f["severity"] == "critical" for f in upd_body["findings"])
    assert any(f["criterion"] == "1.1.1_alt_text" and f["severity"] == "critical" for f in upd_body["findings"])
    assert any(f["criterion"] == "1.3.2_reading_order" and f["severity"] == "warning" for f in upd_body["findings"])

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "wcag_accessibility_audit" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_delete = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert after_delete.status_code == 404


def test_r30_f66_invalid_hex_dag_cycle_and_resilience_controls(client: TestClient) -> None:
    bad_hex = _sample_payload()
    bad_hex["fg_hex"] = "not-a-hex"
    bad_resp = client.post(PRIMARY_PREFIX, json=bad_hex, headers=_headers(idem="f66-bad-hex"))
    assert bad_resp.status_code == 400

    cyclic = _sample_payload()
    cyclic["reading_order_edges"] = [["heading", "body"], ["body", "heading"]]
    resp = client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f66-cycle"))
    assert resp.status_code == 400

    for _ in range(5):
        f66_mod.BREAKER.record_failure("tenant-cb")
    cb_resp = client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer"))
    assert cb_resp.status_code == 503

    f66_mod.LIMITER._state["tenant-rl"] = (0.0, f66_mod.time.monotonic())
    rl_resp = client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer"))
    assert rl_resp.status_code == 429
