"""Positive and negative regression tests for R30-F44 (Multi-Player CRDT Slide Canvas & Pins)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch9.r30_f44_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch9.r30_f44_crdt_slide_canvas import (
    CIRCUIT_BREAKER,
    EVENT_TYPE,
    LIMITER,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f44_crdt_slide_canvas import (  # noqa: F401
    CrdtCanvasPinF44,
    CrdtSlideDocF44,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = PRIMARY_PREFIX


@pytest.fixture()
def f44_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f44-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_F44_SECRET", "test-f44-sign-secret-0123456789abcdef")
    CIRCUIT_BREAKER.reset()
    LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f44.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(router)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _hdrs(tenant_id: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(tenant_id=tenant_id, actor_id=f"u-{tenant_id}", roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f44_auth_rbac_and_dag_cycle_rejection(f44_client: TestClient) -> None:
    payload = {"deck_id": "d1", "slide_id": "s1"}

    # 401 unauthenticated
    unauth = f44_client.post(BASE_URL, json=payload)
    assert unauth.status_code == 401
    assert "no-store" in unauth.headers.get("cache-control", "")

    # 403 viewer write denied
    denied = f44_client.post(BASE_URL, headers=_hdrs(role="viewer", idem="v1"), json=payload)
    assert denied.status_code == 403
    assert "no-store" in denied.headers.get("cache-control", "")

    # 400 missing idempotency key
    assert f44_client.post(BASE_URL, headers=_hdrs(role="editor"), json=payload).status_code == 400

    # 400 DAG cycle rejection via Kahn's algorithm
    cyclic = f44_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="cycle-1"),
        json={
            "deck_id": "d1",
            "slide_id": "s1",
            "layer_dependencies": {"layer_a": ["layer_b"], "layer_b": ["layer_a"]},
        },
    )
    assert cyclic.status_code == 400
    assert cyclic.json()["code"] == "R30_F44_LAYER_DAG_CYCLE"


def test_f44_crud_vector_clock_idempotency_tenant_isolation_lock_sse_delete(
    f44_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "deck_id": "deck-44",
        "slide_id": "slide-1",
        "vector_clock": {"node-a": 3, "node-b": 1},
        "remote_vector_clock": {"node-a": 2, "node-b": 5, "node-c": 1},
        "crdt_state": {"title": "Architecture"},
        "sync_p95_ms": 22.4,
        "deck_slide_count": 60,
        "layer_dependencies": {"overlay": ["content"], "content": ["background"]},
        "pins": [{"x_pos": 25.5, "y_pos": 75.0, "comment_text": "Align header"}],
    }

    # 201 create + deterministic vector-clock merge + per-slide split
    r1 = f44_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f44-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    doc_id = body["id"]
    assert body["vector_clock"] == {"node-a": 3, "node-b": 5, "node-c": 1}
    assert body["sync_sla_met"] is True
    assert body["per_slide_split"] is True
    assert len(body["pins"]) == 1
    assert body["cloudevent"]["type"] == EVENT_TYPE

    # Idempotency dedup (200 replay)
    r2 = f44_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f44-idem-1"), json=payload)
    assert r2.status_code == 200 and r2.json()["id"] == doc_id

    # 200 list/get on both primary and alias prefixes
    lst = f44_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert lst.status_code == 200 and lst.json()["total"] == 1
    assert "no-store" in lst.headers.get("cache-control", "")

    alias_get = f44_client.get(f"{ALIAS_PREFIX}/{doc_id}", headers=_hdrs("tenant-a", "viewer"))
    assert alias_get.status_code == 200 and alias_get.json()["id"] == doc_id
    assert "no-store" in alias_get.headers.get("cache-control", "")

    # Tenant isolation (404 across tenants)
    assert f44_client.get(f"{BASE_URL}/{doc_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404

    # 409 optimistic lock conflict
    conflict = f44_client.patch(
        f"{BASE_URL}/{doc_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 99, "status": "LOCKED"},
    )
    assert conflict.status_code == 409

    # 200 PATCH with vector-clock merge + new pin
    patched = f44_client.patch(
        f"{BASE_URL}/{doc_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={
            "expected_version": 1,
            "status": "LOCKED",
            "vector_clock": {"node-a": 4, "node-b": 2},
            "add_pins": [{"x_pos": 10.0, "y_pos": 20.0, "comment_text": "Check margins"}],
        },
    )
    assert patched.status_code == 200
    p_body = patched.json()
    assert p_body["version"] == 2
    assert p_body["status"] == "LOCKED"
    assert p_body["vector_clock"] == {"node-a": 4, "node-b": 5, "node-c": 1}
    assert len(p_body["pins"]) == 2
    assert "no-store" in patched.headers.get("cache-control", "")

    # SSE CloudEvent stream
    sse = f44_client.get(f"{BASE_URL}/events/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f44-idem-1", "LOCKED", "abc")

    # 200 DELETE cascade
    deleted = f44_client.delete(f"{BASE_URL}/{doc_id}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert "no-store" in deleted.headers.get("cache-control", "")
    assert f44_client.get(f"{BASE_URL}/{doc_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404

    # 429 rate limit check
    monkeypatch.setattr(LIMITER, "capacity", 5.0)
    monkeypatch.setattr(LIMITER, "refill_per_sec", 0.01)
    LIMITER.reset()
    statuses = [
        f44_client.post(BASE_URL, headers=_hdrs("tenant-rl", "editor", f"rl-{i}"), json=payload).status_code
        for i in range(8)
    ]
    assert 429 in statuses
