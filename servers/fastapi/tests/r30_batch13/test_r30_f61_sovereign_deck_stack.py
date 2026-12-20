"""Automated positive and negative regression tests for R30-F61 Sovereign Deck Stack."""

from __future__ import annotations

import asyncio

import models.sql.r30_f61_sovereign_deck_stack  # noqa: F401
import pytest
from api.v2.r30_batch13.r30_f61_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch13 import r30_f61_sovereign_deck_stack as f61_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f61_sovereign_deck_stack import AirgapEgressAuditF61
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select

SAMPLE_DIGEST = "a" * 64


@pytest.fixture()
def test_env(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'f61_test.db'}"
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
    f61_mod.BREAKER._failures.clear()
    f61_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc, session_factory
    asyncio.run(engine.dispose())


def _headers(tenant: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant, actor_id=f"actor-{tenant}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def _valid_payload(**overrides):
    base = {
        "deployment_name": "airgap-core-01",
        "runtime_engine": "ollama",
        "model_digest_sha256": SAMPLE_DIGEST,
        "storage_backend": "minio",
        "airgap_egress_policy": "zero_egress",
        "helm_chart_version": "1.2.0",
        "egress_endpoints": ["http://ollama.svc.cluster.local:11434"],
        "dependency_nodes": ["storage", "runtime", "api"],
        "dependency_edges": [["storage", "runtime"], ["runtime", "api"]],
    }
    base.update(overrides)
    return base


def test_f61_auth_and_rbac_enforcement(test_env):
    client, _ = test_env
    assert client.get(PRIMARY_PREFIX).status_code == 401
    res_forbidden = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", role="viewer", idem="v-deny-f61"),
        json=_valid_payload(),
    )
    assert res_forbidden.status_code == 403


def test_f61_crud_alias_hmac_idempotency_tenant_isolation_lock_and_cascade(test_env):
    client, session_factory = test_env
    payload = _valid_payload()

    res1 = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f61-1"), json=payload)
    assert res1.status_code == 201
    assert res1.headers.get("Cache-Control") == "no-store"
    body = res1.json()
    assert body["attestation_valid"] is True
    assert "kind: SovereignDeckStack" in body["manifest_yaml"]
    assert body["cloudevent"]["type"] == f61_mod.EVENT_TYPE
    assert len(body["audits"]) == 1
    assert body["audits"][0]["compliance_status"] == "compliant"
    item_id = body["id"]

    # Idempotency replay returns 200 with same ID
    res_dup = client.post(PRIMARY_PREFIX, headers=_headers("tenant-a", idem="idem-f61-1"), json=payload)
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == item_id

    # Alias list and get work identically
    res_alias_list = client.get(ALIAS_PREFIX, headers=_headers("tenant-a", role="viewer"))
    assert res_alias_list.status_code == 200
    assert res_alias_list.headers.get("Cache-Control") == "no-store"
    assert res_alias_list.json()["count"] == 1
    res_alias_get = client.get(f"{ALIAS_PREFIX}/{item_id}", headers=_headers("tenant-a", role="viewer"))
    assert res_alias_get.status_code == 200
    assert res_alias_get.json()["id"] == item_id

    # Tenant isolation returns 404
    assert client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-b", role="viewer")).status_code == 404

    # Optimistic locking conflict returns 409
    assert (
        client.patch(
            f"{PRIMARY_PREFIX}/{item_id}",
            headers=_headers("tenant-a"),
            json={"expected_version": 99, "status": "paused"},
        ).status_code
        == 409
    )

    # Valid update increments version and keeps HMAC valid
    res_ok = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        headers=_headers("tenant-a"),
        json={"expected_version": 1, "helm_chart_version": "1.3.0", "status": "paused"},
    )
    assert res_ok.status_code == 200
    updated = res_ok.json()
    assert updated["version"] == 2
    assert updated["helm_chart_version"] == "1.3.0"
    assert updated["attestation_valid"] is True

    # Cascading delete removes child audit rows
    res_del = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers("tenant-a"))
    assert res_del.status_code == 200
    assert res_del.json()["cascade_deleted_audits"] is True

    async def _count_audits() -> int:
        async with session_factory() as s:
            rows = (
                await s.execute(
                    select(AirgapEgressAuditF61).where(AirgapEgressAuditF61.deployment_id == item_id)
                )
            ).scalars().all()
            return len(rows)

    assert asyncio.run(_count_audits()) == 0


def test_f61_dag_cycle_zero_egress_breaker_rate_limit_and_sse(test_env, monkeypatch):
    client, _ = test_env

    # DAG cycle rejected with 400
    res_cyc = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-cyc-61"),
        json=_valid_payload(
            dependency_nodes=["n1", "n2"],
            dependency_edges=[["n1", "n2"], ["n2", "n1"]],
        ),
    )
    assert res_cyc.status_code == 400

    # Zero-egress violation rejected with 400
    res_egress = client.post(
        PRIMARY_PREFIX,
        headers=_headers("tenant-a", idem="idem-egress-61"),
        json=_valid_payload(
            airgap_egress_policy="zero_egress",
            egress_endpoints=["https://api.openai.com/v1/chat/completions"],
        ),
    )
    assert res_egress.status_code == 400

    # SSE stream works on both primary and alias prefixes
    for prefix in (PRIMARY_PREFIX, ALIAS_PREFIX):
        res_sse = client.get(f"{prefix}/events", headers=_headers("tenant-a", role="viewer"))
        assert res_sse.status_code == 200
        assert "text/event-stream" in res_sse.headers["content-type"]
        assert res_sse.headers.get("Cache-Control") == "no-store"

    # Circuit breaker trips at 5 failures -> 503
    for _ in range(5):
        f61_mod.BREAKER.record_failure("tenant-cb-61")
    res_cb = client.get(PRIMARY_PREFIX, headers=_headers("tenant-cb-61", role="viewer"))
    assert res_cb.status_code == 503

    # Adaptive token-bucket rate limiter returns 429
    monkeypatch.setattr(f61_mod.LIMITER, "capacity", 5.0)
    monkeypatch.setattr(f61_mod.LIMITER, "refill_per_sec", 0.01)
    f61_mod.LIMITER._state.clear()
    codes = [
        client.get(PRIMARY_PREFIX, headers=_headers("tenant-rl-61", role="viewer")).status_code
        for _ in range(7)
    ]
    assert 429 in codes


def test_f61_fail_closed_production_secret(monkeypatch):
    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.delenv("RJ_GAMMA_F61_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    with pytest.raises(Exception) as exc_info:
        f61_mod.compute_attestation_hmac("t1", "k1", "active", SAMPLE_DIGEST, SAMPLE_DIGEST)
    assert getattr(exc_info.value, "status_code", None) == 500
