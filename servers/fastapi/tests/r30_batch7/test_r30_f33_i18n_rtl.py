"""Positive and negative regression tests for R30-F33 (Full i18n, RTL & Regional Compliance Pack)."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from api.v2.r30_batch7.r30_f33_router import API_V2_R30_F33_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch7.r30_f33_i18n_rtl import (
    EVENT_TYPE,
    F33_CIRCUIT_BREAKER,
    F33_RATE_LIMITER,
    MAX_GZIP_BUNDLE_BYTES,
    verify_hmac_checksum,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f33_i18n_rtl import (  # noqa: F401
    RjGammaI18nMessageKeysF33,
    RjGammaI18nOverrideBundlesF33,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

BASE_URL = "/api/v2/rj_gamma/full-i18n-rtl-regional-compliance-pack"


@pytest.fixture()
def f33_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f33-auth-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f33-sign-secret-0123456789abcdef")
    F33_CIRCUIT_BREAKER.reset()
    F33_RATE_LIMITER.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'f33.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init())

    app = FastAPI()
    app.include_router(API_V2_R30_F33_ROUTER, prefix="/api/v2")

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
        actor_id=f"u-{tenant_id}",
        tenant_id=tenant_id,
        roles=[role],
    )
    h = {"Authorization": f"Bearer {tok}"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


def test_f33_auth_rbac_missing_idempotency_and_icu_validation(
    f33_client: TestClient,
) -> None:
    r401 = f33_client.post(
        BASE_URL,
        json={"locale": "en-US", "messages": {"hi": "Hello {name}"}},
    )
    assert r401.status_code == 401
    assert "no-store" in r401.headers.get("cache-control", "")

    r403 = f33_client.post(
        BASE_URL,
        headers=_hdrs(role="viewer", idem="f33-v1"),
        json={"locale": "en-US", "messages": {"hi": "Hello {name}"}},
    )
    assert r403.status_code == 403
    assert "no-store" in r403.headers.get("cache-control", "")

    r400_idem = f33_client.post(
        BASE_URL,
        headers=_hdrs(role="editor"),
        json={"locale": "en-US", "messages": {"hi": "Hello {name}"}},
    )
    assert r400_idem.status_code == 400
    assert r400_idem.json()["code"] == "R30_MISSING_IDEMPOTENCY_KEY"
    assert "no-store" in r400_idem.headers.get("cache-control", "")

    r400_icu = f33_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f33-bad-icu"),
        json={"locale": "en-US", "messages": {"broken": "Hello {name"}},
    )
    assert r400_icu.status_code == 400
    assert r400_icu.json()["code"] == "R30_F33_INVALID_ICU"
    assert "no-store" in r400_icu.headers.get("cache-control", "")

    r422_extra = f33_client.post(
        BASE_URL,
        headers=_hdrs(role="editor", idem="f33-extra"),
        json={
            "locale": "en-US",
            "messages": {"hi": "Hello {name}"},
            "unexpected_field": True,
        },
    )
    assert r422_extra.status_code == 422
    assert "no-store" in r422_extra.headers.get("cache-control", "")


def test_f33_rtl_autodetection_gzip_download_idor_lock_sse_and_delete(
    f33_client: TestClient,
) -> None:
    payload = {
        "locale": "ar-SA",
        "compliance_region": "GDPR",
        "messages": {
            "greeting": "مرحبا {name}",
            "items": "{count, plural, one {# عنصر} other {# عناصر}}",
        },
    }
    r1 = f33_client.post(
        BASE_URL,
        headers=_hdrs("tenant-a", "editor", "f33-idem-1"),
        json=payload,
    )
    assert r1.status_code == 201, r1.text
    assert "no-store" in r1.headers.get("cache-control", "")
    body = r1.json()
    assert body["text_direction"] == "rtl"
    assert body["compliance_region"] == "GDPR"
    assert body["gzip_bytes"] < MAX_GZIP_BUNDLE_BYTES
    assert body["sla_ok"] is True
    bundle_id = body["bundle_id"]

    # Check other RTL and LTR locales
    for rtl_locale in ("he-IL", "fa-IR", "ur-PK"):
        res = f33_client.post(
            BASE_URL,
            headers=_hdrs("tenant-a", "editor", f"f33-{rtl_locale}"),
            json={"locale": rtl_locale, "compliance_region": "DPDP", "messages": {"ok": "OK"}},
        )
        assert res.status_code == 201
        assert res.json()["text_direction"] == "rtl"
        assert "no-store" in res.headers.get("cache-control", "")

    ltr_res = f33_client.post(
        BASE_URL,
        headers=_hdrs("tenant-a", "editor", "f33-en-US"),
        json={"locale": "en-US", "compliance_region": "CCPA", "messages": {"ok": "OK"}},
    )
    assert ltr_res.status_code == 201
    assert ltr_res.json()["text_direction"] == "ltr"

    # Idempotent replay returns 200 with identical bundle_id
    r2 = f33_client.post(
        BASE_URL,
        headers=_hdrs("tenant-a", "editor", "f33-idem-1"),
        json=payload,
    )
    assert r2.status_code == 200
    assert r2.json()["bundle_id"] == bundle_id
    assert "no-store" in r2.headers.get("cache-control", "")

    # List endpoint
    listed = f33_client.get(BASE_URL, headers=_hdrs("tenant-a", "viewer"))
    assert listed.status_code == 200
    assert listed.json()["total"] == 5
    assert "no-store" in listed.headers.get("cache-control", "")

    # Cross-tenant IDOR blocked on GET/bundle/PATCH/stream/DELETE
    assert f33_client.get(f"{BASE_URL}/{bundle_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404
    assert f33_client.get(f"{BASE_URL}/{bundle_id}/bundle", headers=_hdrs("tenant-b", "admin")).status_code == 404
    assert f33_client.get(f"{BASE_URL}/{bundle_id}/stream", headers=_hdrs("tenant-b", "admin")).status_code == 404
    assert (
        f33_client.patch(
            f"{BASE_URL}/{bundle_id}",
            headers=_hdrs("tenant-b", "admin"),
            json={"expected_version": 1, "status": "ARCHIVED"},
        ).status_code
        == 404
    )
    assert f33_client.delete(f"{BASE_URL}/{bundle_id}", headers=_hdrs("tenant-b", "admin")).status_code == 404

    # Downloadable gzipped bundle artifact
    dl = f33_client.get(f"{BASE_URL}/{bundle_id}/bundle", headers=_hdrs("tenant-a", "viewer"))
    assert dl.status_code == 200
    assert "application/gzip" in dl.headers.get("content-type", "")
    assert "no-store" in dl.headers.get("cache-control", "")
    sha_hdr = dl.headers.get("x-artifact-sha256", "")
    assert sha_hdr == hashlib.sha256(dl.content).hexdigest()
    assert len(dl.content) < MAX_GZIP_BUNDLE_BYTES
    decompressed = json.loads(gzip.decompress(dl.content).decode("utf-8"))
    assert decompressed["locale"] == "ar-SA"
    assert decompressed["text_direction"] == "rtl"
    assert decompressed["compliance_region"] == "GDPR"

    # Optimistic locking (409 on stale version, 200 on current)
    stale = f33_client.patch(
        f"{BASE_URL}/{bundle_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 99, "status": "ARCHIVED"},
    )
    assert stale.status_code == 409
    assert "no-store" in stale.headers.get("cache-control", "")

    patched = f33_client.patch(
        f"{BASE_URL}/{bundle_id}",
        headers=_hdrs("tenant-a", "editor"),
        json={"expected_version": 1, "status": "ARCHIVED", "compliance_region": "LGPD"},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["status"] == "ARCHIVED"
    assert patched.json()["compliance_region"] == "LGPD"
    assert "no-store" in patched.headers.get("cache-control", "")

    # HMAC verification helper
    patched_body = patched.json()
    assert verify_hmac_checksum(
        patched_body["audit_checksum"],
        "tenant-a",
        "f33-idem-1",
        "ARCHIVED",
        patched_body["bundle_sha256"],
    )
    assert not verify_hmac_checksum(
        "0" * 64,
        "tenant-a",
        "f33-idem-1",
        "ARCHIVED",
        patched_body["bundle_sha256"],
    )

    # SSE stream
    sse = f33_client.get(f"{BASE_URL}/{bundle_id}/stream", headers=_hdrs("tenant-a", "viewer"))
    assert sse.status_code == 200
    assert EVENT_TYPE in sse.text
    assert "no-store" in sse.headers.get("cache-control", "")

    # Cascading delete
    deleted = f33_client.delete(f"{BASE_URL}/{bundle_id}", headers=_hdrs("tenant-a", "editor"))
    assert deleted.status_code == 200
    assert "no-store" in deleted.headers.get("cache-control", "")
    assert f33_client.get(f"{BASE_URL}/{bundle_id}", headers=_hdrs("tenant-a", "viewer")).status_code == 404


def test_f33_rate_limiter_and_circuit_breaker(f33_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(F33_RATE_LIMITER, 'capacity', 5.0)
    monkeypatch.setattr(F33_RATE_LIMITER, 'refill_per_sec', 0.01)
    # Open circuit breaker for tenant-cb (5 failures in 30s)
    for _ in range(5):
        F33_CIRCUIT_BREAKER.record_failure("tenant-cb")
    cb_res = f33_client.post(
        BASE_URL,
        headers=_hdrs("tenant-cb", "editor", "f33-cb-1"),
        json={"locale": "fr-FR", "compliance_region": "GDPR", "messages": {"hi": "Bonjour"}},
    )
    assert cb_res.status_code == 201
    assert cb_res.json()["degraded_fallback_used"] is True

    # Exhaust token bucket limiter for tenant-rl -> 429
    hit_429 = False
    for i in range(15):
        res = f33_client.post(
            BASE_URL,
            headers=_hdrs("tenant-rl", "editor", f"f33-rl-{i}"),
            json={"locale": "en-US", "messages": {"k": f"val {i}"}},
        )
        if res.status_code == 429:
            hit_429 = True
            assert "no-store" in res.headers.get("cache-control", "")
            break
    assert hit_429 is True
