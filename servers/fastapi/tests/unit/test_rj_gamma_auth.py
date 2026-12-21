"""Positive and negative unit tests for centralized fail-closed RJ Gamma API v2 auth guard."""

from __future__ import annotations

from types import SimpleNamespace

from api.v2.rj_gamma_auth import (
    RjGammaAuthError,
    authenticate_request,
    issue_signed_bearer_token,
)
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient


def _build_test_app() -> FastAPI:
    app = FastAPI()

    @app.get("/protected/read")
    async def read_item(request: Request, tenant_id: str | None = None):
        try:
            principal = authenticate_request(
                request, required_role="viewer", requested_tenant_id=tenant_id
            )
            return {
                "actor_id": principal.actor_id,
                "tenant_id": principal.tenant_id,
                "roles": sorted(principal.roles),
            }
        except RjGammaAuthError as exc:
            return exc.to_response()

    @app.post("/protected/write")
    async def write_item(request: Request):
        try:
            principal = authenticate_request(request, required_role="editor")
            return {"ok": True, "tenant_id": principal.tenant_id}
        except RjGammaAuthError as exc:
            return exc.to_response()

    @app.delete("/protected/delete")
    async def delete_item(request: Request):
        try:
            principal = authenticate_request(request, required_role="admin")
            return {"deleted": True, "tenant_id": principal.tenant_id}
        except RjGammaAuthError as exc:
            return exc.to_response()

    return app


def test_missing_or_spoofed_headers_fail_closed_with_401_and_no_store() -> None:
    client = TestClient(_build_test_app())
    resp = client.get(
        "/protected/read",
        headers={
            "x-tenant-id": "tenant-spoof",
            "x-actor-id": "attacker",
            "x-actor-roles": "owner,admin",
            "x-actor-permissions": "*",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["code"] == "UNAUTHENTICATED"
    assert resp.headers.get("cache-control") == "no-store"


def test_tampered_and_expired_bearer_tokens_return_401() -> None:
    client = TestClient(_build_test_app())
    valid_token = issue_signed_bearer_token(
        actor_id="user-1", tenant_id="tenant-a", roles=["admin"]
    )
    tampered = valid_token[:-4] + ("aaaa" if not valid_token.endswith("aaaa") else "bbbb")
    r_tampered = client.get("/protected/read", headers={"Authorization": f"Bearer {tampered}"})
    assert r_tampered.status_code == 401
    assert r_tampered.json()["code"] == "UNAUTHENTICATED"

    expired = issue_signed_bearer_token(
        actor_id="user-1", tenant_id="tenant-a", roles=["admin"], ttl_seconds=-10
    )
    r_expired = client.get("/protected/read", headers={"Authorization": f"Bearer {expired}"})
    assert r_expired.status_code == 401
    assert r_expired.json()["code"] == "UNAUTHENTICATED"
    assert r_expired.headers["cache-control"] == "no-store"

    wrong_iss = issue_signed_bearer_token(
        actor_id="user-1", tenant_id="tenant-a", roles=["admin"], issuer="evil-issuer"
    )
    r_iss = client.get("/protected/read", headers={"Authorization": f"Bearer {wrong_iss}"})
    assert r_iss.status_code == 401
    assert r_iss.json()["code"] == "UNAUTHENTICATED"


def test_tenant_header_mismatch_and_tenant_param_mismatch_return_403() -> None:
    client = TestClient(_build_test_app())
    tok = issue_signed_bearer_token(actor_id="u1", tenant_id="tenant-a", roles=["editor"])

    r_hdr = client.get(
        "/protected/read",
        headers={"Authorization": f"Bearer {tok}", "x-tenant-id": "tenant-b"},
    )
    assert r_hdr.status_code == 403
    assert r_hdr.json()["code"] == "TENANT_HEADER_MISMATCH"
    assert r_hdr.headers.get("cache-control") == "no-store"

    r_param = client.get(
        "/protected/read?tenant_id=tenant-b",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_param.status_code == 403
    assert r_param.json()["code"] == "TENANT_MISMATCH"


def test_empty_roles_and_viewer_write_downgrade_return_403_forbidden_role() -> None:
    client = TestClient(_build_test_app())
    empty_roles_tok = issue_signed_bearer_token(actor_id="u-empty", tenant_id="tenant-a", roles=[])
    r_empty = client.get("/protected/read", headers={"Authorization": f"Bearer {empty_roles_tok}"})
    assert r_empty.status_code == 403
    assert r_empty.json()["code"] == "FORBIDDEN_ROLE"

    viewer_tok = issue_signed_bearer_token(actor_id="u-view", tenant_id="tenant-a", roles=["viewer"])
    assert client.get("/protected/read", headers={"Authorization": f"Bearer {viewer_tok}"}).status_code == 200
    r_write = client.post("/protected/write", headers={"Authorization": f"Bearer {viewer_tok}"})
    assert r_write.status_code == 403
    assert r_write.json()["code"] == "FORBIDDEN_ROLE"

    editor_tok = issue_signed_bearer_token(actor_id="u-edit", tenant_id="tenant-a", roles=["editor"])
    assert client.post("/protected/write", headers={"Authorization": f"Bearer {editor_tok}"}).status_code == 200
    assert client.delete("/protected/delete", headers={"Authorization": f"Bearer {editor_tok}"}).status_code == 403

    admin_tok = issue_signed_bearer_token(actor_id="u-admin", tenant_id="tenant-a", roles=["admin"])
    assert client.delete("/protected/delete", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 200


def test_verified_session_state_principal_is_accepted() -> None:
    app = _build_test_app()

    @app.middleware("http")
    async def attach_session(request: Request, call_next):
        request.state.auth_principal = SimpleNamespace(
            user_id="session-tenant-1", is_admin=True, method="jwt"
        )
        return await call_next(request)

    client = TestClient(app)
    r = client.delete("/protected/delete")
    assert r.status_code == 200
    assert r.json()["tenant_id"] == "session-tenant-1"
