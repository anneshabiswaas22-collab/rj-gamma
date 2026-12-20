"""Automated positive and negative regression tests for R30-F69 Doc/Transcript Ingest."""

from __future__ import annotations

import asyncio

import models.sql.r30_f69_doc_transcript_ingest  # noqa: F401
import pytest
from api.v2.r30_batch14.r30_f69_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch14 import r30_f69_doc_transcript_ingest as f69_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f69.db"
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
    f69_mod.BREAKER._failures.clear()
    f69_mod.LIMITER._state.clear()
    with TestClient(app) as tc:
        yield tc
    asyncio.run(engine.dispose())


def _headers(
    tenant: str = "tenant-a",
    role: str = "editor",
    idem: str | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(tenant_id=tenant, actor_id="actor-1", roles=[role])
    hdrs = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
    if idem:
        hdrs["Idempotency-Key"] = idem
    return hdrs


def _sample_payload() -> dict:
    return {
        "deck_id": "deck-q1-kickoff",
        "source_type": "meeting_transcript",
        "source_filename": "q1-planning-sync.txt",
        "ephemeral_retention": True,
        "raw_chunks": [
            {
                "label": "Revenue Goals",
                "citation_ref": "transcript:00:02:15",
                "text": "Revenue Goals\nTarget $24M ARR by Q4 with 120% net retention.",
            },
            {
                "label": "Hiring Plan",
                "citation_ref": "transcript:00:11:40",
                "text": "Hiring Plan\nAdd 6 backend engineers and 3 enterprise AEs in H1.",
            },
        ],
        "dependency_nodes": ["n1", "n2"],
        "dependency_edges": [["n1", "n2"]],
    }


def test_r30_f69_crud_idempotency_optimistic_lock_and_isolation(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(role="viewer"),
    )
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f69-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["ephemeral_retention"] is True
    assert len(body["source_sha256"]) == 64
    assert body["slide_count"] == 2
    assert body["citation_anchor_count"] == 2
    assert len(body["slide_nodes"]) == 2
    assert body["slide_nodes"][0]["slide_order"] == 1
    assert body["slide_nodes"][0]["source_citation_ref"] == "transcript:00:02:15"
    assert body["cloudevent"]["specversion"] == "1.0"
    assert body["cloudevent"]["type"] == f69_mod.EVENT_TYPE
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f69-idem-001"),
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
        json={"expected_version": 99, "source_filename": "stale.txt"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={
            "expected_version": 1,
            "source_filename": "q1-planning-sync-v2.txt",
            "status": "archived",
            "raw_chunks": [
                {
                    "label": "Updated Summary",
                    "citation_ref": "transcript:00:25:00",
                    "text": "Updated Summary\nLocked Q1 OKRs with engineering leadership.",
                }
            ],
        },
        headers=_headers(),
    )
    assert updated.status_code == 200
    updated_body = updated.json()
    assert updated_body["version"] == 2
    assert updated_body["status"] == "archived"
    assert updated_body["slide_count"] == 1
    assert len(updated_body["slide_nodes"]) == 1

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "doc_transcript_ingest" in sse.text

    sse_short = client.get(f"{PRIMARY_PREFIX}/events", headers=_headers(role="viewer"))
    assert sse_short.status_code == 200
    assert "doc_transcript_ingest" in sse_short.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    after_del = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert after_del.status_code == 404


def test_r30_f69_empty_content_dag_cycle_and_resilience(client: TestClient) -> None:
    empty_payload = _sample_payload()
    empty_payload["raw_chunks"] = []
    empty_resp = client.post(
        PRIMARY_PREFIX,
        json=empty_payload,
        headers=_headers(idem="f69-empty"),
    )
    assert empty_resp.status_code == 400

    blank_payload = _sample_payload()
    blank_payload["raw_chunks"] = [{"label": "Blank", "citation_ref": "pdf:p1", "text": "   \n\t  "}]
    blank_resp = client.post(
        PRIMARY_PREFIX,
        json=blank_payload,
        headers=_headers(idem="f69-blank"),
    )
    assert blank_resp.status_code == 400

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["n1", "n2"], ["n2", "n1"]]
    resp = client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f69-cycle"))
    assert resp.status_code == 400

    for _ in range(5):
        f69_mod.BREAKER.record_failure("tenant-cb")
    cb_resp = client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer"))
    assert cb_resp.status_code == 503

    f69_mod.LIMITER._state["tenant-rl"] = (0.0, f69_mod.time.monotonic())
    rl_resp = client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer"))
    assert rl_resp.status_code == 429


def test_r30_f69_fail_closed_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.delenv("RJ_GAMMA_F69_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    with pytest.raises(Exception) as exc_info:
        f69_mod.compute_hmac_checksum("tenant-a", "idem-1", "ingested", "abc")
    assert getattr(exc_info.value, "status_code", None) == 500
