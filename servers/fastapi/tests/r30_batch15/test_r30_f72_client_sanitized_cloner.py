"""Automated positive and negative regression tests for R30-F72 Client-Sanitized Case-Study Deck Cloner."""

from __future__ import annotations

import asyncio

import models.sql.r30_f72_client_sanitized_cloner  # noqa: F401
import pytest
from api.v2.r30_batch15.r30_f72_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch15 import r30_f72_client_sanitized_cloner as f72_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f72.db"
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
    f72_mod.BREAKER._failures.clear()
    f72_mod.LIMITER._state.clear()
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
        "source_deck_id": "deck-case-study-42",
        "source_client_name": "Acme Corp",
        "replacement_alias": "Global Retail Leader",
        "source_text": (
            "Acme Corp partnered with us to save $2.4M annually. "
            "Contact cfo@acmecorp.example for references. acme corp logo: acme_logo_v2.svg."
        ),
        "logo_refs": ["acme_logo_v2.svg"],
        "dependency_nodes": ["ingest", "redact", "verify_zero_leak"],
        "dependency_edges": [["ingest", "redact"], ["redact", "verify_zero_leak"]],
    }


def test_r30_f72_crud_redaction_idempotency_optimistic_lock_and_isolation(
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
        headers=_headers(idem="f72-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["zero_leak_verified"] is True
    assert "acme corp" not in body["sanitized_text"].lower()
    assert "cfo@acmecorp.example" not in body["sanitized_text"]
    assert "$2.4M" not in body["sanitized_text"]
    assert "acme_logo_v2.svg" not in body["sanitized_text"]
    assert "[REDACTED_EMAIL]" in body["sanitized_text"]
    assert "[REDACTED_METRIC]" in body["sanitized_text"]
    assert "[REDACTED_LOGO]" in body["sanitized_text"]
    assert body["entity_redaction_count"] == 5
    assert len(body["entities"]) == 4
    assert body["cloudevent"]["specversion"] == "1.0"
    assert body["cloudevent"]["type"] == f72_mod.EVENT_TYPE
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f72-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(
        f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(tenant="tenant-b", role="viewer")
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
        json={
            "expected_version": 1,
            "replacement_alias": "Fortune 500 Retailer",
            "status": "approved",
        },
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["status"] == "approved"
    assert "Fortune 500 Retailer" in updated.json()["sanitized_text"]
    assert updated.json()["checksum_valid"] is True

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "client_sanitized_cloner" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_delete = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert after_delete.status_code == 404


def test_r30_f72_alias_leak_cycle_resilience_and_prod_secret_fail_closed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    leaky = _sample_payload()
    leaky["replacement_alias"] = "Former Acme Corp Division"
    assert (
        client.post(PRIMARY_PREFIX, json=leaky, headers=_headers(idem="f72-leak")).status_code == 400
    )

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["ingest", "redact"], ["redact", "ingest"]]
    assert (
        client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f72-cycle")).status_code
        == 400
    )

    for _ in range(5):
        f72_mod.BREAKER.record_failure("tenant-cb")
    assert (
        client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")).status_code
        == 503
    )

    f72_mod.LIMITER._state["tenant-rl"] = (0.0, f72_mod.time.monotonic())
    assert (
        client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")).status_code
        == 429
    )

    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "prod-auth-secret-32-bytes-minimum-key")
    monkeypatch.delenv("RJ_GAMMA_F72_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    prod_resp = client.post(
        PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(idem="f72-prod-secret")
    )
    assert prod_resp.status_code == 500
