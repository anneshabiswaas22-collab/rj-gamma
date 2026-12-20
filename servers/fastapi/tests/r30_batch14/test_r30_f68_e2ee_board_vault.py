"""Automated positive and negative regression tests for R30-F68 Zero-Retention E2EE Board & M&A Vault."""

from __future__ import annotations

import asyncio
import base64

import models.sql.r30_f68_e2ee_board_vault  # noqa: F401
import pytest
from api.v2.r30_batch14.r30_f68_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch14 import r30_f68_e2ee_board_vault as f68_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

VALID_NONCE_HEX = "00112233445566778899aabb"
VALID_AUTH_TAG_HEX = "0123456789abcdef0123456789abcdef"
VALID_CIPHERTEXT_B64 = base64.b64encode(b"sealed-board-memo-payload").decode()


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f68.db"
    engine = create_async_engine(db_url, echo=False)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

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
    f68_mod.BREAKER._failures.clear()
    f68_mod.LIMITER._state.clear()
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
        "deck_id": "deck-project-aurora-ma",
        "vault_name": "Project Aurora Board & M&A Vault",
        "mls_group_id": "mls-grp-aurora-2026",
        "mls_epoch": 1,
        "cipher_suite": "MLS_128_DHKEMX25519_AES128GCM_SHA256",
        "zdr_enforced": True,
        "nonce_hex": VALID_NONCE_HEX,
        "auth_tag_hex": VALID_AUTH_TAG_HEX,
        "ciphertext_b64": VALID_CIPHERTEXT_B64,
        "dependency_nodes": ["epoch-1", "epoch-2", "epoch-3"],
        "dependency_edges": [["epoch-1", "epoch-2"], ["epoch-2", "epoch-3"]],
    }


def test_r30_f68_crud_idempotency_optimistic_lock_and_isolation(
    client: TestClient,
) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(
        PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer")
    )
    assert viewer_write.status_code == 403
    assert viewer_write.headers.get("cache-control") == "no-store"

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f68-idem-001"),
    )
    assert create_resp.status_code == 201
    assert create_resp.headers.get("cache-control") == "no-store"
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["zdr_enforced"] is True
    assert len(body["ciphertext_sha256"]) == 64
    assert len(body["envelopes"]) == 1
    assert body["envelopes"][0]["epoch"] == 1
    assert body["cloudevent"]["specversion"] == "1.0"
    assert (
        body["cloudevent"]["type"]
        == "com.atelier.r30.zero_retention_e2ee_board_ma_vault.v1"
    )
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f68-idem-001"),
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
        json={"expected_version": 99, "vault_name": "Stale Vault Update"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    rotated_ct = base64.b64encode(b"rotated-epoch-2-payload").decode()
    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={
            "expected_version": 1,
            "vault_name": "Project Aurora Vault Final",
            "status": "rotated",
            "nonce_hex": "aabbccddeeff001122334455",
            "auth_tag_hex": "fedcba9876543210fedcba9876543210",
            "ciphertext_b64": rotated_ct,
        },
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["mls_epoch"] == 2
    assert updated.json()["status"] == "rotated"
    assert updated.json()["checksum_valid"] is True

    fetched = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert fetched.status_code == 200
    assert len(fetched.json()["envelopes"]) == 2

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert "e2ee_board_vault" in sse.text

    sse_short = client.get(f"{PRIMARY_PREFIX}/events", headers=_headers(role="viewer"))
    assert sse_short.status_code == 200
    assert "e2ee_board_vault" in sse_short.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    missing = client.get(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(role="viewer"))
    assert missing.status_code == 404


def test_r30_f68_e2ee_envelope_validation_failures(client: TestClient) -> None:
    bad_nonce = _sample_payload()
    bad_nonce["nonce_hex"] = "short"
    assert (
        client.post(
            PRIMARY_PREFIX, json=bad_nonce, headers=_headers(idem="f68-bad-nonce")
        ).status_code
        == 400
    )

    bad_tag = _sample_payload()
    bad_tag["auth_tag_hex"] = "zzzz" * 8
    assert (
        client.post(
            PRIMARY_PREFIX, json=bad_tag, headers=_headers(idem="f68-bad-tag")
        ).status_code
        == 400
    )

    empty_ct = _sample_payload()
    empty_ct["ciphertext_b64"] = ""
    assert (
        client.post(
            PRIMARY_PREFIX, json=empty_ct, headers=_headers(idem="f68-empty-ct")
        ).status_code
        == 400
    )

    bad_b64 = _sample_payload()
    bad_b64["ciphertext_b64"] = "!!!not-base64!!!"
    assert (
        client.post(
            PRIMARY_PREFIX, json=bad_b64, headers=_headers(idem="f68-bad-b64")
        ).status_code
        == 400
    )

    no_zdr = _sample_payload()
    no_zdr["zdr_enforced"] = False
    assert (
        client.post(
            PRIMARY_PREFIX, json=no_zdr, headers=_headers(idem="f68-no-zdr")
        ).status_code
        == 400
    )


def test_r30_f68_dag_cycle_and_resilience_controls(client: TestClient) -> None:
    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["epoch-1", "epoch-2"], ["epoch-2", "epoch-1"]]
    resp = client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f68-cycle"))
    assert resp.status_code == 400

    for _ in range(5):
        f68_mod.BREAKER.record_failure("tenant-cb")
    cb_resp = client.get(
        PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")
    )
    assert cb_resp.status_code == 503

    f68_mod.LIMITER._state["tenant-rl"] = (0.0, f68_mod.time.monotonic())
    rl_resp = client.get(
        PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")
    )
    assert rl_resp.status_code == 429


def test_r30_f68_prod_secret_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RJ_GAMMA_ENV", "production")
    monkeypatch.delenv("RJ_GAMMA_F68_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    with pytest.raises(f68_mod.HTTPException) as exc_info:
        f68_mod.compute_hmac_checksum("t", "k", "sealed", "h")
    assert exc_info.value.status_code == 500
