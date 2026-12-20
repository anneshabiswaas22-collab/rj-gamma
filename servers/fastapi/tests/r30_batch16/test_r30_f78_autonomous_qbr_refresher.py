"""Automated positive and negative regression tests for R30-F78 Autonomous QBR Refresher."""

from __future__ import annotations

import asyncio

import models.sql.r30_f78_autonomous_qbr_refresher  # noqa: F401
import pytest
from api.v2.r30_batch16.r30_f78_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch16 import r30_f78_autonomous_qbr_refresher as f78_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f78.db"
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
    f78_mod.BREAKER._failures.clear()
    f78_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(
    tenant: str = "tenant-a", role: str = "editor", idem: str | None = None
) -> dict[str, str]:
    token = issue_signed_bearer_token(tenant_id=tenant, actor_id="actor-1", roles=[role])
    hdrs = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
    if idem:
        hdrs["Idempotency-Key"] = idem
    return hdrs


def _sample_payload() -> dict:
    return {
        "deck_id": "deck-board-q4-2026",
        "fiscal_quarter": "FY26-Q4",
        "cron_schedule": "0 6 1 */3 *",
        "hitl_draft_only": True,
        "anomaly_threshold_pct": 15.0,
        "metric_variances": {
            "revenue_growth_pct": 24.5,
            "churn_rate_pct": 16.0,
            "gross_margin_pct": -3.2,
        },
        "dependency_nodes": ["pull_erp", "diff_metrics", "draft_slides"],
        "dependency_edges": [["pull_erp", "diff_metrics"], ["diff_metrics", "draft_slides"]],
    }


def test_r30_f78_crud_idempotency_optimistic_lock_and_isolation(
    client: TestClient,
) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(
        PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer")
    )
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f78-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["signature_valid"] is True
    assert body["hitl_draft_only"] is True
    assert body["anomaly_count"] == 2
    assert body["status"] == "cfo_review"
    assert len(body["anomalies"]) == 2
    assert all(a["cfo_highlighted"] is True for a in body["anomalies"])
    by_metric = {a["metric_name"]: a for a in body["anomalies"]}
    assert by_metric["revenue_growth_pct"]["severity"] == "high"
    assert by_metric["churn_rate_pct"]["severity"] == "medium"
    assert body["cloudevent"]["specversion"] == "1.0"
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f78-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers(tenant="tenant-b", role="viewer"),
    )
    assert cross_tenant.status_code == 404

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "status": "approved"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "status": "approved"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["status"] == "approved"
    assert updated.json()["signature_valid"] is True

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "autonomous_qbr_refresher" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_delete = client.get(
        f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer")
    )
    assert after_delete.status_code == 404


def test_r30_f78_hitl_guard_no_anomaly_draft_cycle_and_resilience(
    client: TestClient,
) -> None:
    hitl_bypass = _sample_payload()
    hitl_bypass["hitl_draft_only"] = False
    assert (
        client.post(
            PRIMARY_PREFIX, json=hitl_bypass, headers=_headers(idem="f78-hitl")
        ).status_code
        == 400
    )

    clean_payload = _sample_payload()
    clean_payload["metric_variances"] = {"revenue_growth_pct": 5.0, "churn_rate_pct": -2.0}
    clean_resp = client.post(
        PRIMARY_PREFIX, json=clean_payload, headers=_headers(idem="f78-clean")
    )
    assert clean_resp.status_code == 201
    assert clean_resp.json()["anomaly_count"] == 0
    assert clean_resp.json()["status"] == "draft_ready"

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["pull_erp", "diff_metrics"], ["diff_metrics", "pull_erp"]]
    assert (
        client.post(
            PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f78-cycle")
        ).status_code
        == 400
    )

    for _ in range(5):
        f78_mod.BREAKER.record_failure("tenant-cb")
    assert (
        client.get(
            PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")
        ).status_code
        == 503
    )

    f78_mod.LIMITER._state["tenant-rl"] = (0.0, f78_mod.time.monotonic())
    assert (
        client.get(
            PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")
        ).status_code
        == 429
    )
