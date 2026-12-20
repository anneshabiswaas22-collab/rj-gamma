"""Automated positive and negative regression tests for R30-F73 Custom Slide-Component SDK."""

from __future__ import annotations

import asyncio
import json

import models.sql.r30_f73_custom_slide_component_sdk  # noqa: F401
import pytest
from api.v2.r30_batch15.r30_f73_router import ALIAS_PREFIX, PRIMARY_PREFIX, router
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch15 import r30_f73_custom_slide_component_sdk as f73_mod
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel


@pytest.fixture()
def client(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/r30_f73.db"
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
    f73_mod.BREAKER._failures.clear()
    f73_mod.LIMITER._state.clear()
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
        "component_name": "MetricCalloutCard",
        "semver": "1.2.0",
        "sandbox_policy": "allow-scripts",
        "tsx_source": (
            "export function MetricCalloutCard({ title, value }: "
            "{ title: string; value: string }) { "
            "return <div className='rounded-xl border p-4'><h3>{title}</h3><p>{value}</p></div>; }"
        ),
        "zod_schema_json": json.dumps(
            {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "value": {"type": "string"},
                },
            }
        ),
        "dependency_nodes": ["tsx_lint", "schema_parse", "bundle_register"],
        "dependency_edges": [["tsx_lint", "schema_parse"], ["schema_parse", "bundle_register"]],
    }


def test_r30_f73_crud_idempotency_optimistic_lock_and_isolation(client: TestClient) -> None:
    unauth = client.get(PRIMARY_PREFIX)
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer_write = client.post(
        PRIMARY_PREFIX, json=_sample_payload(), headers=_headers(role="viewer")
    )
    assert viewer_write.status_code == 403

    create_resp = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f73-idem-001"),
    )
    assert create_resp.status_code == 201
    body = create_resp.json()
    assert body["checksum_valid"] is True
    assert body["sandbox_policy"] == "allow-scripts"
    assert body["semver"] == "1.2.0"
    assert len(body["schema_versions"]) == 1
    assert body["schema_versions"][0]["prop_count"] == 2
    assert body["cloudevent"]["specversion"] == "1.0"
    assert body["cloudevent"]["type"] == f73_mod.EVENT_TYPE
    item_id = body["id"]

    replay = client.post(
        PRIMARY_PREFIX,
        json=_sample_payload(),
        headers=_headers(idem="f73-idem-001"),
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == item_id

    alias_list = client.get(ALIAS_PREFIX, headers=_headers(role="viewer"))
    assert alias_list.status_code == 200
    assert alias_list.json()["count"] == 1

    cross_tenant = client.get(
        f"{PRIMARY_PREFIX}/{item_id}", headers=_headers(tenant="tenant-b", role="viewer")
    )
    assert cross_tenant.status_code == 404

    stale = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 99, "status": "published"},
        headers=_headers(),
    )
    assert stale.status_code == 409

    updated = client.patch(
        f"{PRIMARY_PREFIX}/{item_id}",
        json={"expected_version": 1, "semver": "1.3.0", "status": "published"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    updated_body = updated.json()
    assert updated_body["version"] == 2
    assert updated_body["status"] == "published"
    assert updated_body["semver"] == "1.3.0"
    assert len(updated_body["schema_versions"]) == 2

    sse = client.get(f"{ALIAS_PREFIX}/events/stream", headers=_headers(role="viewer"))
    assert sse.status_code == 200
    assert "custom_slide_component_sdk" in sse.text

    deleted = client.delete(f"{PRIMARY_PREFIX}/{item_id}", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_r30_f73_security_validation_cycle_and_resilience_controls(client: TestClient) -> None:
    for idx, unsafe_snippet in enumerate(
        (
            "<div><script>alert(1)</script></div>",
            "const x = eval('1+1');",
            "const fn = Function('return 1');",
            "<div dangerouslySetInnerHTML={{ __html: raw }} />",
            "window.top.location.href = 'https://evil.example';",
            "const c = document.cookie;",
        )
    ):
        bad_tsx = _sample_payload()
        bad_tsx["tsx_source"] = unsafe_snippet
        resp = client.post(PRIMARY_PREFIX, json=bad_tsx, headers=_headers(idem=f"f73-tsx-{idx}"))
        assert resp.status_code == 400

    bad_policy = _sample_payload()
    bad_policy["sandbox_policy"] = "allow-scripts allow-same-origin"
    assert (
        client.post(PRIMARY_PREFIX, json=bad_policy, headers=_headers(idem="f73-policy")).status_code
        == 400
    )

    bad_semver = _sample_payload()
    bad_semver["semver"] = "v1.0.x"
    assert (
        client.post(PRIMARY_PREFIX, json=bad_semver, headers=_headers(idem="f73-semver")).status_code
        == 400
    )

    bad_schema = _sample_payload()
    bad_schema["zod_schema_json"] = "{not-valid-json"
    assert (
        client.post(PRIMARY_PREFIX, json=bad_schema, headers=_headers(idem="f73-schema")).status_code
        == 400
    )

    cyclic = _sample_payload()
    cyclic["dependency_edges"] = [["tsx_lint", "schema_parse"], ["schema_parse", "tsx_lint"]]
    assert (
        client.post(PRIMARY_PREFIX, json=cyclic, headers=_headers(idem="f73-cycle")).status_code
        == 400
    )

    for _ in range(5):
        f73_mod.BREAKER.record_failure("tenant-cb")
    assert (
        client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-cb", role="viewer")).status_code
        == 503
    )

    f73_mod.LIMITER._state["tenant-rl"] = (0.0, f73_mod.time.monotonic())
    assert (
        client.get(PRIMARY_PREFIX, headers=_headers(tenant="tenant-rl", role="viewer")).status_code
        == 429
    )
