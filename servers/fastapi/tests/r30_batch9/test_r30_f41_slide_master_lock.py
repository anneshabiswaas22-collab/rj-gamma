"""Positive and negative regression tests for R30-F41 (Lossless .potx/.pptx Slide-Master Lock)."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch9.r30_f41_router import router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch9.r30_f41_slide_master_lock import (
    CIRCUIT_BREAKER,
    EVENT_TYPE,
    LIMITER,
    F41DomainError,
    _signing_secret,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f41_slide_master_lock import (  # noqa: F401
    SlideMasterSlotAuditF41,
    SlideMasterVaultF41,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/lossless-potx-pptx-slide-master-lock"
ALIAS_URL = "/api/v2/rj_gamma/f41/slide-masters"


@pytest.fixture()
def f41_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f41-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_F41_SECRET", "test-f41-sign-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_ENV", "test")
    CIRCUIT_BREAKER.reset()
    LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f41.db'}")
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


def _hdrs(
    tenant_id: str = "tenant-a",
    role: str = "editor",
    idem: str | None = None,
) -> dict[str, str]:
    tok = issue_signed_bearer_token(
        tenant_id=tenant_id,
        actor_id=f"u-{tenant_id}",
        roles=[role],
    )
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f41_auth_rbac_and_production_secret_fail_closed(
    f41_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {"template_name": "Board-Deck", "file_format": ".potx"}
    # 401 unauthenticated
    r_unauth = f41_client.post(BASE_URL, json=payload)
    assert r_unauth.status_code == 401
    assert "no-store" in r_unauth.headers.get("cache-control", "")

    # 403 viewer write denied
    r_forbid = f41_client.post(
        BASE_URL,
        headers=_hdrs(role="viewer", idem="v-deny-1"),
        json=payload,
    )
    assert r_forbid.status_code == 403

    # Production secret fail-closed
    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.delenv("RJ_GAMMA_F41_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    with pytest.raises(F41DomainError) as exc_info:
        _signing_secret()
    assert exc_info.value.status_code == 500


def test_f41_crud_idempotency_tenant_isolation_lock_and_sse(
    f41_client: TestClient,
) -> None:
    xml = "<p:sldMaster><p:cSld name='Master'/></p:sldMaster>"
    digest = hashlib.sha256(xml.encode()).hexdigest()
    payload = {
        "template_name": "Executive-Master",
        "file_format": ".potx",
        "master_xml_content": xml,
        "master_xml_sha256": digest,
        "locked_slots": ["title", "body", "footer"],
        "requested_slots": ["title", "body"],
        "inheritance_edges": [["root", "section"], ["section", "content"]],
        "exotic_xml_fallback": False,
    }

    # 201 create + no-store header
    r1 = f41_client.post(
        BASE_URL, headers=_hdrs("tenant-a", "editor", "f41-idem-1"), json=payload
    )
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    master_id = body["master_id"]
    assert body["master_xml_sha256"] == digest
    assert body["master_intact_pct"] == 100.0
    assert body["cloudevent"]["type"] == EVENT_TYPE

    # Idempotency dedup (200 replay)
    r2 = f41_client.post(
        BASE_URL, headers=_hdrs("tenant-a", "editor", "f41-idem-1"), json=payload
    )
    assert r2.status_code == 200
    assert r2.json()["master_id"] == master_id

    # 200 list + get (primary and alias prefixes)
    r_list = f41_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert r_list.status_code == 200 and r_list.json()["total"] == 1
    assert "no-store" in r_list.headers.get("cache-control", "")

    r_alias = f41_client.get(f"{ALIAS_URL}/{master_id}", headers=_hdrs("tenant-a", "viewer"))
    assert r_alias.status_code == 200 and r_alias.json()["master_id"] == master_id

    # Tenant isolation (404 across tenants)
    r_idor = f41_client.get(f"{BASE_URL}/{master_id}", headers=_hdrs("tenant-b", "admin"))
    assert r_idor.status_code == 404

    # 400 DAG cycle rejection
    r_cycle = f41_client.post(
        BASE_URL,
        headers=_hdrs("tenant-a", "editor", "f41-cycle-1"),
        json={
            "template_name": "Cycle-Deck",
            "file_format": ".pptx",
            "inheritance_edges": [["a", "b"], ["b", "c"], ["c", "a"]],
        },
    )
    assert r_cycle.status_code == 400
    assert r_cycle.json()["code"] == "R30_F41_DAG_CYCLE"

    # 400 unauthorized slot mutation rejected when fallback disabled
    r_mut = f41_client.post(
        BASE_URL,
        headers=_hdrs("tenant-a", "editor", "f41-mut-deny"),
        json={
            "template_name": "Bad-Slot-Deck",
            "file_format": ".potx",
            "locked_slots": ["title"],
            "requested_slots": ["title", "unauthorized_header"],
            "exotic_xml_fallback": False,
        },
    )
    assert r_mut.status_code == 400
    assert r_mut.json()["code"] == "R30_F41_UNAUTHORIZED_MASTER_MUTATION"

    # 200 PATCH + 409 optimistic lock conflict
    r_conflict = f41_client.patch(
        f"{BASE_URL}/{master_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 99, "status": "VERIFIED"},
    )
    assert r_conflict.status_code == 409

    r_patch = f41_client.patch(
        f"{BASE_URL}/{master_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "VERIFIED", "template_name": "Executive-Master-v2"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["version"] == 2
    assert r_patch.json()["status"] == "VERIFIED"
    assert "no-store" in r_patch.headers.get("cache-control", "")

    # HMAC verification negative check
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f41-idem-1", "VERIFIED", digest, "abc")

    # SSE stream check
    r_sse = f41_client.get(f"{BASE_URL}/events/stream", headers=_hdrs("tenant-a", "viewer"))
    assert r_sse.status_code == 200
    assert EVENT_TYPE in r_sse.text
    assert "no-store" in r_sse.headers.get("cache-control", "")

    # 200 DELETE cascade
    r_del = f41_client.delete(f"{BASE_URL}/{master_id}", headers=_hdrs("tenant-a", "editor"))
    assert r_del.status_code == 200 and r_del.json()["deleted"] is True
    assert "no-store" in r_del.headers.get("cache-control", "")
    assert f41_client.get(f"{BASE_URL}/{master_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f41_rate_limit_429(f41_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(LIMITER, "capacity", 5.0)
    monkeypatch.setattr(LIMITER, "refill_per_sec", 0.01)
    LIMITER.reset()

    payload = {"template_name": "RateLimit-Deck", "file_format": ".potx"}
    statuses = [
        f41_client.post(
            BASE_URL,
            headers=_hdrs("tenant-rl", "editor", f"f41-rl-{i}"),
            json=payload,
        ).status_code
        for i in range(8)
    ]
    assert 429 in statuses
