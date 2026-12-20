"""Positive and negative regression tests for R30-F31 (Air-Gapped Sovereign Docker/Helm Bundle)."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch7.r30_f31_router import API_V2_R30_F31_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch7.r30_f31_sovereign_bundle import (
    F31_CIRCUIT_BREAKER,
    F31_RATE_LIMITER,
    F31DomainError,
    _signing_secret,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f31_sovereign_bundle import (  # noqa: F401
    RjGammaDeploymentDriftEventF31,
    RjGammaDeploymentReleaseMetaF31,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/air-gapped-sovereign-docker-helm-bundle"


@pytest.fixture()
def f31_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f31-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f31-sign-secret-0123456789abcdef")
    F31_CIRCUIT_BREAKER.reset()
    F31_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f31.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F31_ROUTER, prefix="/api/v2")

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_async_session] = _override
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def _hdrs(tenant_id: str = "tenant-a", role: str = "editor", idem: str | None = None) -> dict[str, str]:
    tok = issue_signed_bearer_token(actor_id=f"u-{tenant_id}", tenant_id=tenant_id, roles=[role])
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f31_auth_rbac_validation_and_missing_idempotency(f31_client: TestClient) -> None:
    r401 = f31_client.post(BASE_URL, json={"release_tag": "v1.0.0"})
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f31_client.post(
        BASE_URL,
        headers=_hdrs(role="viewer", idem="f31-v1"),
        json={"release_tag": "v1.0.0"},
    )
    assert r403.status_code == 403
    assert "no-store" in r403.headers.get("cache-control", "")

    r400 = f31_client.post(
        BASE_URL,
        headers=_hdrs(role="editor"),
        json={"release_tag": "v1.0.0"},
    )
    assert r400.status_code == 400
    assert "no-store" in r400.headers.get("cache-control", "")

    bad_chart = f31_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f31-bad-chart"),
        json={"release_tag": "v1.0.0", "chart_version": "not-semver"},
    )
    assert bad_chart.status_code == 400

    bad_digest = f31_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f31-bad-digest"),
        json={"release_tag": "v1.0.0", "image_digest_sha256": "deadbeef"},
    )
    assert bad_digest.status_code == 400

    extra_field = f31_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f31-extra"),
        json={"release_tag": "v1.0.0", "unexpected": True},
    )
    assert extra_field.status_code == 422


def test_f31_lifecycle_reconcile_helm_export_idor_lock_sse_and_delete(f31_client: TestClient) -> None:
    payload = {
        "release_tag": "v2.1.0-sovereign",
        "chart_version": "2.1.0",
        "registry_mirror": "registry.airgap.internal/rj-gamma",
        "airgapped_mode": True,
        "replicas": 3,
        "enable_tls": True,
    }
    r1 = f31_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f31-idem-1"), json=payload)
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    assert body["status"] == "SYNCED"
    assert body["airgapped_mode"] is True
    assert body["sla_ok"] is True
    assert body["cold_boot_estimate_seconds"] < 90.0
    assert "airgappedMode: true" in body["helm_values_yaml"]
    release_id = body["release_id"]

    # Idempotent replay returns 200 with same release_id
    r2 = f31_client.post(BASE_URL, headers=_hdrs("tenant-a", "editor", "f31-idem-1"), json=payload)
    assert r2.status_code == 200
    assert r2.json()["release_id"] == release_id
    assert "no-store" in r2.headers.get("cache-control", "")

    # List endpoint
    listed = f31_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert "no-store" in listed.headers.get("cache-control", "")

    # Cross-tenant IDOR blocked on all item endpoints
    assert f31_client.get(f"{BASE_URL}/{release_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404
    assert (
        f31_client.post(
            f"{BASE_URL}/{release_id}/reconcile",
            headers=_hdrs("tenant-b", "admin"),
            json={"component": "api-server"},
        ).status_code
        == 404
    )
    assert (
        f31_client.get(f"{BASE_URL}/{release_id}/helm-values", headers=_hdrs("tenant-b", "admin")).status_code == 404
    )
    assert f31_client.get(f"{BASE_URL}/{release_id}/stream", headers=_hdrs("tenant-b", "admin")).status_code == 404
    assert f31_client.delete(f"{BASE_URL}/{release_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404

    # Helm values YAML export with verified SHA-256 header
    yaml_res = f31_client.get(f"{BASE_URL}/{release_id}/helm-values", headers=_hdrs("tenant-a", "viewer"))
    assert yaml_res.status_code == 200
    assert "text/yaml" in yaml_res.headers.get("content-type", "")
    assert "no-store" in yaml_res.headers.get("cache-control", "")
    expected_sha = hashlib.sha256(yaml_res.content).hexdigest()
    assert yaml_res.headers.get("x-artifact-sha256") == expected_sha

    # GitOps drift detection & reconcile
    rec = f31_client.post(
        f"{BASE_URL}/{release_id}/reconcile",
        headers=_hdrs("tenant-a", "editor"),
        json={"component": "api-server", "observed_digest": "a" * 64, "force_reconcile": True},
    )
    assert rec.status_code == 200
    assert "no-store" in rec.headers.get("cache-control", "")
    rec_body = rec.json()
    assert rec_body["drift_detected"] is True
    assert rec_body["reconciled"] is True
    assert rec_body["version"] == 2
    assert len(rec_body["drift_events"]) == 1

    # Optimistic lock conflict (409) & valid patch (200)
    stale = f31_client.patch(
        f"{BASE_URL}/{release_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "ARCHIVED"},
    )
    assert stale.status_code == 409
    assert "no-store" in stale.headers.get("cache-control", "")

    ok_patch = f31_client.patch(
        f"{BASE_URL}/{release_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 2, "status": "ARCHIVED"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["version"] == 3
    assert "no-store" in ok_patch.headers.get("cache-control", "")

    # SSE stream
    sse = f31_client.get(f"{BASE_URL}/{release_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert "com.atelier.r30.air_gapped_sovereign_docker_helm_bundle.v1" in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    # HMAC helper verification
    assert not verify_hmac_checksum("0" * 64, "tenant-a", "f31-idem-1", "ARCHIVED", "abc")

    # Cascading delete
    deleted = f31_client.delete(f"{BASE_URL}/{release_id}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200
    assert "no-store" in deleted.headers.get("cache-control", "")
    assert f31_client.get(f"{BASE_URL}/{release_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f31_rate_limit_circuit_breaker_and_prod_secret(
    f31_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Exhaust token bucket limiter
    F31_RATE_LIMITER._state["tenant-rl"] = (0.0, 1e12)
    r429 = f31_client.post(
        BASE_URL,
        headers=_hdrs("tenant-rl", "editor", "f31-rl-1"),
        json={"release_tag": "v1.0.0"},
    )
    assert r429.status_code == 429
    assert "no-store" in r429.headers.get("cache-control", "")

    # Circuit breaker triggers degraded fallback flag
    for _ in range(5):
        F31_CIRCUIT_BREAKER.record_failure("tenant-cb")
    res = f31_client.post(
        BASE_URL,
        headers=_hdrs("tenant-cb", "editor", "f31-cb-1"),
        json={"release_tag": "v1.0.0-cb"},
    )
    assert res.status_code == 201
    assert res.json()["degraded_fallback_used"] is True

    # Production secret must fail closed
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("RJ_GAMMA_SIGNING_SECRET", raising=False)
    monkeypatch.delenv("RJ_GAMMA_AUTH_SECRET", raising=False)
    with pytest.raises(F31DomainError) as exc_info:
        _signing_secret()
    assert exc_info.value.status_code == 500
