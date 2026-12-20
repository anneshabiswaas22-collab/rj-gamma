"""Positive and negative pytest suite for R30-F43 (Evidence-Anchored Citation & Fact-Guard)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch9.r30_f43_router import router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch9.r30_f43_citation_fact_guard import (
    CIRCUIT_BREAKER,
    EVENT_TYPE,
    LIMITER,
    F43DomainError,
    _signing_secret,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f43_citation_fact_guard import (  # noqa: F401
    EvidenceCitationF43,
    FactGuardVerdictF43,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/evidence-anchored-citation-fact-guard"
ALIAS_URL = "/api/v2/rj_gamma/f43/citations"


@pytest.fixture()
def f43_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f43-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_F43_SECRET", "test-f43-sign-secret-0123456789abcdef")
    monkeypatch.delenv("RJ_GAMMA_ENV", raising=False)
    CIRCUIT_BREAKER.reset()
    LIMITER.reset()
    monkeypatch.setattr(LIMITER, "capacity", 60.0)
    monkeypatch.setattr(LIMITER, "refill_per_sec", 30.0)

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f43.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(router)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _hdrs(tenant_id: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant_id, actor_id=f"u-{tenant_id}", roles=[role])
    headers = {"Authorization": f"Bearer {tok}"}
    if idem:
        headers["Idempotency-Key"] = idem
    return headers


def test_f43_auth_rbac_and_validation_errors(f43_client: TestClient) -> None:
    payload = {"deck_id": "deck-1", "slide_index": 0, "claim_text": "Revenue grew steadily."}

    # 401 unauthenticated
    r_unauth = f43_client.post(BASE_URL, json=payload)
    assert r_unauth.status_code == 401
    assert "no-store" in r_unauth.headers.get("cache-control", "")

    # 403 viewer write denied
    r_forbid = f43_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="v-deny"), json=payload)
    assert r_forbid.status_code == 403
    assert "no-store" in r_forbid.headers.get("cache-control", "")

    # 400 missing Idempotency-Key
    r_missing = f43_client.post(BASE_URL, headers=_hdrs(role="editor"), json=payload)
    assert r_missing.status_code == 400

    # 400 DAG cycle rejection
    r_cycle = f43_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="dag-cycle-1"),
        json={
            "deck_id": "deck-1",
            "slide_index": 1,
            "claim_text": "Cyclic claim",
            "dependency_edges": [["a", "b"], ["b", "c"], ["c", "a"]],
        },
    )
    assert r_cycle.status_code == 400
    assert r_cycle.json()["code"] == "R30_F43_DAG_CYCLE"

    # 400 external leak blocked when zero_external_leaks=True
    r_leak = f43_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="leak-1"),
        json={
            "deck_id": "deck-1",
            "slide_index": 2,
            "claim_text": "See https://evil.example.com/leak for details",
            "zero_external_leaks": True,
        },
    )
    assert r_leak.status_code == 400
    assert r_leak.json()["code"] == "R30_F43_EXTERNAL_LEAK_BLOCKED"


def test_f43_create_grounded_and_verify_badge_and_idempotency(f43_client: TestClient) -> None:
    grounded_payload = {
        "deck_id": "deck-2",
        "slide_index": 0,
        "claim_text": "Gross margin reached 72%.",
        "source_chunk_id": "chunk-abc-1",
    }
    r1 = f43_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "idem-grounded"), json=grounded_payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    d1 = r1.json()
    assert d1["verify_badge_required"] is False
    assert d1["badge"] == "Grounded"
    assert d1["status"] == "GROUNDED"
    assert d1["footnote_label"] == "S1 [chunk:chunk-abc-1]"
    assert d1["threshold_passed"] is True
    assert d1["cloudevent"]["type"] == EVENT_TYPE

    # Idempotency dedup returns 200 with same citation_id
    r1_dup = f43_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "idem-grounded"), json=grounded_payload)
    assert r1_dup.status_code == 200
    assert r1_dup.json()["citation_id"] == d1["citation_id"]

    # Create without source_chunk_id attaches [Verify] badge
    ungrounded_payload = {
        "deck_id": "deck-2",
        "slide_index": 1,
        "claim_text": "Projected churn drops sharply.",
        "source_chunk_id": None,
    }
    r2 = f43_client.post(ALIAS_URL, headers=_hdrs("tenant-a", "editor", "idem-verify"), json=ungrounded_payload)
    assert r2.status_code == 201, r2.text
    assert "no-store" in r2.headers.get("cache-control", "")
    d2 = r2.json()
    assert d2["verify_badge_required"] is True
    assert d2["badge"] == "[Verify]"
    assert "[Verify]" in d2["footnote_label"]
    assert d2["status"] == "NEEDS_VERIFY"


def test_f43_list_get_tenant_isolation_patch_lock_sse_and_delete(f43_client: TestClient) -> None:
    payload = {
        "deck_id": "deck-3",
        "slide_index": 0,
        "claim_text": "ARR reached $10M.",
        "source_chunk_id": "chunk-arr-9",
    }
    created = f43_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "idem-life"), json=payload)
    assert created.status_code == 201
    cid = created.json()["citation_id"]

    # List & Get
    listed = f43_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert listed.status_code == 200
    assert "no-store" in listed.headers.get("cache-control", "")
    assert listed.json()["total"] == 1

    fetched = f43_client.get(f"{BASE_URL}/{cid}", headers=_hdrs("tenant-a", "viewer"))
    assert fetched.status_code == 200
    assert "no-store" in fetched.headers.get("cache-control", "")

    # Cross-tenant isolation -> 404
    cross = f43_client.get(f"{BASE_URL}/{cid}", headers=_hdrs("tenant-b", "admin"))
    assert cross.status_code == 404

    # PATCH valid (200) -> removes source_chunk_id so [Verify] badge attaches
    patched = f43_client.patch(
        f"{BASE_URL}/{cid}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "source_chunk_id": None},
    )
    assert patched.status_code == 200
    assert "no-store" in patched.headers.get("cache-control", "")
    assert patched.json()["version"] == 2
    assert patched.json()["verify_badge_required"] is True

    # PATCH stale expected_version -> 409 conflict
    conflict = f43_client.patch(
        f"{BASE_URL}/{cid}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "claim_text": "Stale update"},
    )
    assert conflict.status_code == 409

    # SSE stream contains CloudEvent type
    sse = f43_client.get(f"{BASE_URL}/events/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert "no-store" in sse.headers.get("cache-control", "")
    assert EVENT_TYPE in sse.text

    # Verify HMAC helper rejects invalid checksum
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "idem-life", "NEEDS_VERIFY", "abc")

    # Cascading DELETE -> 200, subsequent GET -> 404
    deleted = f43_client.delete(f"{BASE_URL}/{cid}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert "no-store" in deleted.headers.get("cache-control", "")
    assert f43_client.get(f"{BASE_URL}/{cid}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f43_rate_limit_and_production_secret_fail_closed(
    f43_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(LIMITER, "capacity", 5.0)
    monkeypatch.setattr(LIMITER, "refill_per_sec", 0.01)
    payload = {"deck_id": "deck-rl", "slide_index": 0, "claim_text": "Quota check claim."}
    statuses = [
        f43_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", f"rl-{i}"), json=payload).status_code
        for i in range(7)
    ]
    assert 429 in statuses

    # Fail-closed production secret check
    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.delenv("RJ_GAMMA_F43_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    with pytest.raises(F43DomainError) as exc_info:
        _signing_secret()
    assert exc_info.value.status_code == 500
