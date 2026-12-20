"""Comprehensive positive & negative regression tests for R30-F14 (Hybrid Lexical-Vector Search Adapter)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch3.r30_f14_router import API_V2_R30_F14_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch3.r30_f14_hybrid_search import (
    EVENT_TYPE,
    F14_CIRCUIT_BREAKER,
    F14_RATE_LIMITER,
    SCHEMA_VERSION,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f14_hybrid_search import (
    RjGammaSearchDocF14,
    RjGammaSearchSyncCheckpointF14,
)
from services.database import get_async_session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r24-hybrid-lexical-vector-search-adapter"

SAMPLE_DOCS = [
    {
        "doc_key": "doc-alpha",
        "title": "Hybrid Search Engine Guide",
        "body_text": "Okapi BM25 lexical scoring fused with quantized 8-bit cosine ANN vector similarity using RRF.",
    },
    {
        "doc_key": "doc-beta",
        "title": "Quarterly Finance Deck",
        "body_text": "Revenue margins, EBITDA projections, and regional cash flow variance review for Q4.",
    },
    {
        "doc_key": "doc-gamma",
        "title": "Vector Index Tuning Notes",
        "body_text": "Quantized cosine similarity search latency optimization and embedding compression strategies.",
    },
]


@pytest.fixture()
def f14_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f14-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f14-auth-secret-0123456789abcdef")
    F14_RATE_LIMITER.reset()
    F14_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f14_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F14_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client, session_maker
    asyncio.run(engine.dispose())


def _auth_headers(
    tenant_id: str,
    role: str = "editor",
    idem: str | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    if extra:
        headers.update(extra)
    return headers


def test_f14_auth_rbac_and_idor_fail_closed(f14_env) -> None:
    client, _ = f14_env
    res = client.post(BASE_URL, json={"index_name": "idx-a", "documents": SAMPLE_DOCS})
    assert res.status_code == 401
    assert res.headers.get("cache-control") == "no-store"

    viewer_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="idem-v1"),
        json={"index_name": "idx-a", "documents": SAMPLE_DOCS},
    )
    assert viewer_res.status_code == 403

    mismatch_res = client.get(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", extra={"x-tenant-id": "tenant-b"}),
    )
    assert mismatch_res.status_code == 403

    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-idor"),
        json={"index_name": "idx-a", "documents": SAMPLE_DOCS},
    )
    assert created.status_code == 201
    cp_id = created.json()["checkpoint_id"]

    assert client.get(f"{BASE_URL}/{cp_id}", headers=_auth_headers("tenant-b", role="viewer")).status_code == 404
    assert (
        client.post(
            f"{BASE_URL}/{cp_id}/query",
            headers=_auth_headers("tenant-b", role="viewer"),
            json={"query": "BM25 RRF"},
        ).status_code
        == 404
    )
    assert client.delete(f"{BASE_URL}/{cp_id}", headers=_auth_headers("tenant-b", role="admin")).status_code == 404


def test_f14_create_idempotency_hmac_seal_and_list(f14_env) -> None:
    client, _ = f14_env
    missing_idem = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"index_name": "idx-main", "documents": SAMPLE_DOCS},
    )
    assert missing_idem.status_code == 400

    payload = {"index_name": "idx-main", "documents": SAMPLE_DOCS, "sync_note": "Initial sync"}
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f14-001")
    created = client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["checksum_valid"] is True
    assert body["document_count"] == 3
    assert body["quantization"] == "int8_symmetric"
    assert body["bm25_params"] == {"k1": 1.5, "b": 0.75}
    assert body["rrf_k"] == 60
    assert body["cloudevent"]["type"] == EVENT_TYPE

    replay = client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"

    conflict = client.post(BASE_URL, headers=headers, json={**payload, "index_name": "idx-other"})
    assert conflict.status_code == 409

    listed = client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listed.status_code == 200
    assert listed.json()["count"] == 1


def test_f14_bm25_quantized_ann_rrf_ranking_and_sla(f14_env) -> None:
    client, _ = f14_env
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-search"),
        json={"index_name": "idx-search", "documents": SAMPLE_DOCS},
    )
    assert created.status_code == 201
    cp_id = created.json()["checkpoint_id"]

    res = client.post(
        f"{BASE_URL}/{cp_id}/query",
        headers=_auth_headers("tenant-a", role="viewer"),
        json={"query": "BM25 quantized cosine RRF", "top_k": 3},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["mode"] == "hybrid_bm25_int8_ann_rrf"
    assert body["degraded_fallback"] is False
    assert body["rrf_k"] == 60
    assert body["latency_ms"] < 45.0
    assert body["sla_within_45ms_p95"] is True
    assert body["cloudevent"]["type"] == EVENT_TYPE

    results = body["results"]
    assert len(results) == 3
    assert results[0]["doc_key"] == "doc-alpha"
    assert results[0]["bm25_score"] > results[1]["bm25_score"]
    assert results[0]["rrf_score"] >= results[1]["rrf_score"] >= results[2]["rrf_score"]


def test_f14_optimistic_lock_sse_stream_and_cascading_delete(f14_env) -> None:
    client, session_maker = f14_env
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-lifecycle"),
        json={"index_name": "idx-life", "documents": SAMPLE_DOCS},
    )
    assert created.status_code == 201
    cp_id = created.json()["checkpoint_id"]

    stale_patch = client.patch(
        f"{BASE_URL}/{cp_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 99, "status": "ARCHIVED"},
    )
    assert stale_patch.status_code == 409

    ok_patch = client.patch(
        f"{BASE_URL}/{cp_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "status": "ARCHIVED", "sync_note": "Frozen snapshot"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 2
    assert ok_patch.json()["status"] == "ARCHIVED"
    assert ok_patch.json()["checksum_valid"] is True

    sse = client.get(f"{BASE_URL}/{cp_id}/stream", headers=_auth_headers("tenant-a", role="viewer"))
    assert sse.status_code == 200
    assert "text/event-stream" in sse.headers.get("content-type", "")
    assert EVENT_TYPE in sse.text

    assert client.delete(f"{BASE_URL}/{cp_id}", headers=_auth_headers("tenant-a", role="editor")).status_code == 403
    admin_del = client.delete(f"{BASE_URL}/{cp_id}", headers=_auth_headers("tenant-a", role="admin"))
    assert admin_del.status_code == 200
    assert admin_del.json()["deleted"] is True
    assert admin_del.json()["deleted_docs_count"] == 3

    async def _verify_cascade() -> tuple[int, int]:
        async with session_maker() as session:
            cps = (
                await session.execute(
                    select(RjGammaSearchSyncCheckpointF14).where(
                        RjGammaSearchSyncCheckpointF14.id == cp_id
                    )
                )
            ).scalars().all()
            docs = (
                await session.execute(
                    select(RjGammaSearchDocF14).where(
                        RjGammaSearchDocF14.checkpoint_id == cp_id
                    )
                )
            ).scalars().all()
            return len(cps), len(docs)

    assert asyncio.run(_verify_cascade()) == (0, 0)


def test_f14_degraded_lexical_only_fallback_and_rate_limit(f14_env) -> None:
    client, _ = f14_env
    created = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-degraded"),
        json={"index_name": "idx-fallback", "documents": SAMPLE_DOCS},
    )
    assert created.status_code == 201
    cp_id = created.json()["checkpoint_id"]

    degraded_res = client.post(
        f"{BASE_URL}/{cp_id}/query",
        headers=_auth_headers(
            "tenant-a",
            role="viewer",
            extra={"X-Simulate-Vector-Degradation": "true"},
        ),
        json={"query": "BM25 RRF lexical", "top_k": 3},
    )
    assert degraded_res.status_code == 200
    d_body = degraded_res.json()
    assert d_body["mode"] == "lexical_only_bm25"
    assert d_body["degraded_fallback"] is True
    assert all(item["vector_score"] == 0.0 and item["vector_rank"] is None for item in d_body["results"])
    assert d_body["results"][0]["doc_key"] == "doc-alpha"

    F14_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl_res = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={"index_name": "idx-rl", "documents": SAMPLE_DOCS},
    )
    assert rl_res.status_code == 429
    assert int(rl_res.headers["retry-after"]) >= 1
