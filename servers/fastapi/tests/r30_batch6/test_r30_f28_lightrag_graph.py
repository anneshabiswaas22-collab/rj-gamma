"""Comprehensive positive & negative pytest suite for R30-F28 (R42 LightRAG Multi-Hop Context Enrichment)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch6.r30_f28_router import API_V2_R30_F28_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch6.r30_f28_lightrag_graph import (
    EVENT_TYPE,
    F28_CIRCUIT_BREAKER,
    F28_RATE_LIMITER,
    SCHEMA_VERSION,
    F28DomainError,
    kahn_validate_entity_dag,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f28_lightrag_graph import (  # noqa: F401
    RjGammaGraphEdgesF28,
    RjGammaGraphSyncEntitiesF28,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/r42-lightrag-multi-hop-context-enrichment"


@pytest.fixture()
def f28_client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f28-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f28-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_LIGHTRAG_SIGNING_SECRET", "test-f28-lightrag-secret-0123456789abcdef")
    F28_RATE_LIMITER.reset()
    F28_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f28_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F28_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f28_auth_rbac_and_missing_idempotency(f28_client: TestClient) -> None:
    unauth = f28_client.post(BASE_URL, json={"graph_name": "Knowledge Graph"})
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    forbidden = f28_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="idem-v1"),
        json={"graph_name": "Knowledge Graph"},
    )
    assert forbidden.status_code == 403
    assert forbidden.headers.get("cache-control") == "no-store"

    missing_idem = f28_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"graph_name": "Knowledge Graph"},
    )
    assert missing_idem.status_code == 400
    assert missing_idem.json()["code"] == "R30_MISSING_IDEMPOTENCY_KEY"
    assert missing_idem.headers.get("cache-control") == "no-store"


def test_f28_kahns_dag_cycle_rejection(f28_client: TestClient) -> None:
    cyclic_payload = {
        "graph_name": "Cyclic Entity Graph",
        "edges": [
            {"source_entity": "ServiceA", "target_entity": "ServiceB", "relation_type": "depends_on"},
            {"source_entity": "ServiceB", "target_entity": "ServiceC", "relation_type": "depends_on"},
            {"source_entity": "ServiceC", "target_entity": "ServiceA", "relation_type": "depends_on"},
        ],
    }
    res = f28_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-cycle"),
        json=cyclic_payload,
    )
    assert res.status_code == 400
    assert res.json()["code"] == "R30_DAG_CYCLE_DETECTED"
    assert res.headers.get("cache-control") == "no-store"

    with pytest.raises(F28DomainError) as exc_info:
        kahn_validate_entity_dag(
            entities=[{"entity_id": "SelfNode"}],
            edges=[{"source_entity": "SelfNode", "target_entity": "SelfNode"}],
        )
    assert exc_info.value.http_status == 400
    assert exc_info.value.code == "R30_DAG_CYCLE_DETECTED"


def test_f28_idempotency_and_2hop_hybrid_query(f28_client: TestClient) -> None:
    payload = {
        "graph_name": "LightRAG Architecture",
        "entities": [
            {
                "entity_id": "ApiGateway",
                "label": "API Gateway",
                "entity_type": "service",
                "summary": "Routes external requests and enforces auth policies",
                "tags": ["edge", "auth"],
            },
            {
                "entity_id": "AuthService",
                "label": "Auth Service",
                "entity_type": "service",
                "summary": "Verifies bearer tokens and tenant scopes",
                "tags": ["auth", "security"],
            },
            {
                "entity_id": "TokenStore",
                "label": "Token Store",
                "entity_type": "database",
                "summary": "Stores revoked token identifiers",
                "tags": ["cache", "security"],
            },
        ],
        "edges": [
            {"source_entity": "ApiGateway", "target_entity": "AuthService", "relation_type": "uses", "weight": 1.5},
            {"source_entity": "AuthService", "target_entity": "TokenStore", "relation_type": "depends_on", "weight": 1.2},
        ],
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f28-001")

    created = f28_client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["entity_count"] == 3
    assert body["edge_count"] == 2
    assert body["checksum_valid"] is True
    assert body["dag_validation"]["dag_valid"] is True
    graph_id = body["graph_id"]

    replay = f28_client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers["x-idempotent-replayed"] == "true"
    assert replay.headers.get("cache-control") == "no-store"

    conflict = f28_client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "graph_name": "Modified Graph"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "R30_IDEMPOTENCY_CONFLICT"

    query_res = f28_client.post(
        f"{BASE_URL}/{graph_id}/query-2hop",
        headers=_auth_headers("tenant-a", role="viewer"),
        json={"query": "bearer tokens", "seed_entities": ["ApiGateway"], "max_hops": 2, "top_k": 5},
    )
    assert query_res.status_code == 200
    assert query_res.headers.get("cache-control") == "no-store"
    q_body = query_res.json()
    assert q_body["sla_ok"] is True
    assert q_body["latency_ms"] < q_body["sla_ms"]
    assert q_body["subgraph"]["node_count"] == 3
    assert q_body["subgraph"]["edge_count"] == 2
    ranked_ids = [item["entity_id"] for item in q_body["ranked_entities"]]
    assert "ApiGateway" in ranked_ids
    assert "AuthService" in ranked_ids
    assert "TokenStore" in ranked_ids


def test_f28_lifecycle_idor_optimistic_lock_sse_delete_and_rate_limit(f28_client: TestClient) -> None:
    created = f28_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="idem-f28-life"),
        json={
            "graph_name": "Lifecycle Graph",
            "source_text": "NodeA depends_on NodeB",
        },
    )
    assert created.status_code == 201
    graph_id = created.json()["graph_id"]

    listing = f28_client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listing.status_code == 200
    assert listing.headers.get("cache-control") == "no-store"
    assert listing.json()["count"] == 1

    # IDOR check: tenant-b cannot read tenant-a's graph
    idor = f28_client.get(
        f"{BASE_URL}/{graph_id}",
        headers=_auth_headers("tenant-b", role="viewer"),
    )
    assert idor.status_code == 404
    assert idor.headers.get("cache-control") == "no-store"

    # Optimistic lock mismatch -> 409
    stale = f28_client.patch(
        f"{BASE_URL}/{graph_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 99, "graph_name": "Stale Update"},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "R30_OPTIMISTIC_LOCK_CONFLICT"

    # Valid incremental PATCH -> v2
    patched = f28_client.patch(
        f"{BASE_URL}/{graph_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={
            "expected_version": 1,
            "graph_name": "Lifecycle Graph v2",
            "source_text": "NodeB produces NodeC",
            "incremental": True,
        },
    )
    assert patched.status_code == 200
    assert patched.headers.get("cache-control") == "no-store"
    p_body = patched.json()
    assert p_body["version"] == 2
    assert p_body["graph_name"] == "Lifecycle Graph v2"
    assert p_body["entity_count"] == 3
    assert p_body["edge_count"] == 2
    assert p_body["checksum_valid"] is True

    # SSE stream
    sse = f28_client.get(
        f"{BASE_URL}/{graph_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert EVENT_TYPE in sse.text

    # Delete requires admin role
    denied_del = f28_client.delete(
        f"{BASE_URL}/{graph_id}",
        headers=_auth_headers("tenant-a", role="editor"),
    )
    assert denied_del.status_code == 403

    deleted = f28_client.delete(
        f"{BASE_URL}/{graph_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.headers.get("cache-control") == "no-store"
    assert deleted.json()["status"] == "DELETED"
    assert deleted.json()["cascaded_edges_deleted"] is True

    after_del = f28_client.get(
        f"{BASE_URL}/{graph_id}",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert after_del.status_code == 404

    # Rate limit -> 429
    F28_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = f28_client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json={"graph_name": "Rate Limited"},
    )
    assert rl.status_code == 429
    assert rl.headers.get("cache-control") == "no-store"
