"""Comprehensive positive & negative pytest suite for R30-F27 (SSO SAML/OIDC, SCIM & Immutable Audit Log)."""

from __future__ import annotations

import asyncio
import time

import pytest
from api.v2.r30_batch6.r30_f27_router import API_V2_R30_F27_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch6.r30_f27_sso_scim import (
    EVENT_TYPE,
    F27_CIRCUIT_BREAKER,
    F27_RATE_LIMITER,
    SCHEMA_VERSION,
    F27DomainError,
    evaluate_propagation_sla,
    map_scim_group_to_rebac_tuples,
    validate_idp_config,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f27_sso_scim import (  # noqa: F401
    RjGammaEnterpriseAuditChainF27,
    RjGammaEnterpriseScimSyncF27,
)
from services.database import get_async_session
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/sso-saml-oidc-scim-immutable-audit-log"


@pytest.fixture()
def f27_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f27-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f27-auth-secret-0123456789abcdef")
    F27_RATE_LIMITER.reset()
    F27_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f27_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F27_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client, session_maker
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


def test_f27_core_validators_and_scim_mapper() -> None:
    issuer = validate_idp_config(
        idp_protocol="OIDC",
        idp_issuer="https://idp.enterprise.example.com/oauth2",
        oidc_client_id="client-123",
    )
    assert issuer == "https://idp.enterprise.example.com/oauth2"

    with pytest.raises(F27DomainError):
        validate_idp_config(idp_protocol="OIDC", idp_issuer="http://idp.example.com/oauth2")

    with pytest.raises(F27DomainError):
        validate_idp_config(idp_protocol="OIDC", idp_issuer="https://127.0.0.1/oauth2")

    with pytest.raises(F27DomainError):
        validate_idp_config(
            idp_protocol="SAML2",
            idp_issuer="https://sso.example.com/saml",
            saml_cert_sha256="not-a-valid-sha256",
        )

    tuples = map_scim_group_to_rebac_tuples(
        tenant_id="tenant-a",
        scim_group="eng-core",
        rebac_relation="editor",
        members=["alice@example.com", "bob@example.com", "alice@example.com"],
    )
    assert len(tuples) == 3
    assert tuples[0]["mapping"] == "eng-core -> role:editor#member"
    assert evaluate_propagation_sla(12.5) is True
    assert evaluate_propagation_sla(50.0) is False


def test_f27_auth_rbac_missing_idempotency_and_invalid_payload(f27_env) -> None:
    client, _ = f27_env
    payload = {
        "idp_protocol": "OIDC",
        "idp_issuer": "https://idp.enterprise.example.com/oauth2",
        "scim_group": "eng-platform",
        "rebac_relation": "editor",
        "members": ["alice@example.com"],
    }

    unauth = client.post(BASE_URL, json=payload)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer = client.post(BASE_URL, headers=_auth_headers("tenant-a", role="viewer", idem="i1"), json=payload)
    assert viewer.status_code == 403
    assert viewer.headers.get("cache-control") == "no-store"

    missing_idem = client.post(BASE_URL, headers=_auth_headers("tenant-a", role="editor"), json=payload)
    assert missing_idem.status_code == 400
    assert missing_idem.headers.get("cache-control") == "no-store"

    bad_issuer = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="i-bad"),
        json={**payload, "idp_issuer": "http://insecure.example.com"},
    )
    assert bad_issuer.status_code == 400
    assert bad_issuer.headers.get("cache-control") == "no-store"

    extra_field = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="i-extra"),
        json={**payload, "unexpected_field": True},
    )
    assert extra_field.status_code == 422
    assert extra_field.headers.get("cache-control") == "no-store"


def test_f27_full_lifecycle_scim_audit_chain_idor_sse_delete_and_rate_limit(f27_env) -> None:
    client, session_maker = f27_env
    payload = {
        "idp_protocol": "SAML2",
        "idp_issuer": "https://idp.enterprise.example.com/saml",
        "scim_group": "design-leads",
        "rebac_relation": "editor",
        "members": ["alice@example.com", "bob@example.com"],
        "saml_entity_id": "urn:enterprise:saml:sp",
        "saml_cert_sha256": "a" * 64,
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f27-001")

    created = client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["status"] == "ACTIVE"
    assert body["checksum_valid"] is True
    assert body["propagation_sla_ok"] is True
    assert body["tuple_count"] == 3
    sync_id = body["sync_id"]

    # Idempotent replay (200) and conflict (409)
    replay = client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers.get("x-idempotent-replayed") == "true"
    assert replay.headers.get("cache-control") == "no-store"

    conflict = client.post(BASE_URL, headers=headers, json={**payload, "rebac_relation": "admin"})
    assert conflict.status_code == 409
    assert conflict.headers.get("cache-control") == "no-store"

    # List & IDOR isolation
    listed = client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listed.status_code == 200
    assert listed.headers.get("cache-control") == "no-store"
    assert listed.json()["count"] == 1

    idor = client.get(f"{BASE_URL}/{sync_id}", headers=_auth_headers("tenant-b", role="viewer"))
    assert idor.status_code == 404
    assert idor.headers.get("cache-control") == "no-store"

    fetched = client.get(f"{BASE_URL}/{sync_id}", headers=_auth_headers("tenant-a", role="viewer"))
    assert fetched.status_code == 200
    assert fetched.headers.get("cache-control") == "no-store"

    # Optimistic locking (409 then 200)
    stale_patch = client.patch(
        f"{BASE_URL}/{sync_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 99, "status": "PAUSED"},
    )
    assert stale_patch.status_code == 409
    assert stale_patch.headers.get("cache-control") == "no-store"

    patched = client.patch(
        f"{BASE_URL}/{sync_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 1, "status": "PAUSED"},
    )
    assert patched.status_code == 200
    assert patched.headers.get("cache-control") == "no-store"
    assert patched.json()["version"] == 2
    assert patched.json()["status"] == "PAUSED"
    assert patched.json()["checksum_valid"] is True

    # Atomic SCIM propagation appends immutable audit entry
    propagated = client.post(
        f"{BASE_URL}/{sync_id}/propagate-scim",
        headers=_auth_headers("tenant-a", role="editor"),
        json={
            "scim_group": "design-leads",
            "rebac_relation": "admin",
            "members": ["alice@example.com", "carol@example.com"],
            "reason": "quarterly_access_review",
        },
    )
    assert propagated.status_code == 200
    assert propagated.headers.get("cache-control") == "no-store"
    prop_body = propagated.json()
    assert prop_body["status"] == "PROPAGATED"
    assert prop_body["tuple_count"] == 3
    assert prop_body["propagation_sla_ok"] is True
    assert prop_body["audit_entry"]["seq_no"] == 3

    # Verify full hash chain (valid)
    verified = client.get(
        f"{BASE_URL}/{sync_id}/verify-audit",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert verified.status_code == 200
    assert verified.headers.get("cache-control") == "no-store"
    assert verified.json()["chain_valid"] is True
    assert verified.json()["entry_count"] == 3

    # SSE stream
    sse = client.get(
        f"{BASE_URL}/{sync_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert EVENT_TYPE in sse.text

    # Tamper detection in audit chain
    async def _tamper_entry() -> None:
        async with session_maker() as session:
            await session.execute(
                update(RjGammaEnterpriseAuditChainF27)
                .where(
                    RjGammaEnterpriseAuditChainF27.sync_id == sync_id,
                    RjGammaEnterpriseAuditChainF27.seq_no == 2,
                )
                .values(action="TAMPERED_ACTION")
            )
            await session.commit()

    asyncio.run(_tamper_entry())
    tampered_verify = client.get(
        f"{BASE_URL}/{sync_id}/verify-audit",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert tampered_verify.status_code == 200
    assert tampered_verify.json()["chain_valid"] is False
    assert tampered_verify.json()["broken_at_seq"] == 2

    # RBAC on DELETE + cascading delete
    forbidden_del = client.delete(
        f"{BASE_URL}/{sync_id}",
        headers=_auth_headers("tenant-a", role="editor"),
    )
    assert forbidden_del.status_code == 403
    assert forbidden_del.headers.get("cache-control") == "no-store"

    deleted = client.delete(
        f"{BASE_URL}/{sync_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.headers.get("cache-control") == "no-store"
    assert deleted.json()["status"] == "DELETED"
    assert deleted.json()["cascaded_audit_entries_deleted"] == 3

    # Confirm 404 after delete
    after_del = client.get(f"{BASE_URL}/{sync_id}", headers=_auth_headers("tenant-a", role="viewer"))
    assert after_del.status_code == 404

    # Rate limit enforcement (429)
    F27_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json=payload,
    )
    assert rl.status_code == 429
    assert rl.headers.get("cache-control") == "no-store"
