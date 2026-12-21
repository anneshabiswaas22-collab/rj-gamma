"""Centralized fail-closed server-side authentication, tenant isolation, and RBAC guard.

All new RJ Gamma API v2 endpoints MUST authenticate via `authenticate_request_async`
(which verifies real database API keys, JWT session cookies, or HMAC-SHA256 signed
tokens using a validated environment secret) or `authenticate_request` (for sync
signed-token callers).

Raw identity or role headers (`x-tenant-id`, `x-actor-id`, `x-actor-roles`,
`x-actor-permissions`) are NEVER trusted as authentication credentials.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

RoleTier = Literal["viewer", "editor", "admin"]

_ROLE_RANK: dict[str, int] = {
    "viewer": 1,
    "editor": 2,
    "admin": 3,
}

_SECRET_LOCK = threading.Lock()
_PROCESS_AUTH_SECRET: bytes | None = None


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Verified server-side principal bound to an authenticated request."""

    tenant_id: str
    actor_id: str
    roles: tuple[str, ...]
    auth_method: Literal["bearer_hmac", "db_api_key", "db_session_jwt", "session_state"]


class RjGammaAuthError(Exception):
    """Structured fail-closed auth error with Cache-Control: no-store."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message

    def to_response(self) -> JSONResponse:
        return JSONResponse(
            status_code=self.status_code,
            content={
                "code": self.code,
                "message": self.message,
                "error": {
                    "code": self.code,
                    "message": self.message,
                },
            },
            headers={"Cache-Control": "no-store"},
        )


def _signing_secret() -> bytes:
    """Load HMAC signing secret from environment; never use a hardcoded literal secret."""
    for env_var in ("RJ_GAMMA_AUTH_SECRET", "RJ_GAMMA_SIGNING_SECRET", "AUTH_SECRET_KEY"):
        raw = (os.getenv(env_var) or "").strip()
        if raw:
            return raw.encode()

    env_mode = (os.getenv("RJ_GAMMA_ENV") or os.getenv("ENV") or "").strip().lower()
    if env_mode in {"prod", "production"}:
        raise RjGammaAuthError(
            500,
            "AUTH_CONFIG_ERROR",
            "RJ_GAMMA_AUTH_SECRET or AUTH_SECRET_KEY must be configured in production.",
        )

    global _PROCESS_AUTH_SECRET
    with _SECRET_LOCK:
        if _PROCESS_AUTH_SECRET is None:
            _PROCESS_AUTH_SECRET = secrets.token_bytes(32)
        return _PROCESS_AUTH_SECRET


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


def issue_signed_bearer_token(
    *,
    tenant_id: str,
    actor_id: str,
    roles: list[str] | tuple[str, ...],
    ttl_seconds: int = 3600,
    issuer: str = "rj-gamma",
) -> str:
    """Issue an HMAC-SHA256 signed Bearer token (`rjgv1.<payload>.<sig>`)."""
    payload = {
        "iss": issuer,
        "tenant_id": tenant_id,
        "actor_id": actor_id,
        "roles": list(roles),
        "exp": int(time.time()) + ttl_seconds,
    }
    raw_payload = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    encoded = _b64url_encode(raw_payload)
    sig = hmac.new(_signing_secret(), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"rjgv1.{encoded}.{_b64url_encode(sig)}"


def verify_signed_bearer_token(token: str) -> AuthenticatedPrincipal:
    """Verify an HMAC-SHA256 signed Bearer token with constant-time comparison."""
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "rjgv1":
        raise RjGammaAuthError(401, "UNAUTHENTICATED", "Malformed authentication token.")

    encoded_payload, encoded_sig = parts[1], parts[2]
    try:
        payload_bytes = encoded_payload.encode("ascii")
        actual_sig = _b64url_decode(encoded_sig)
    except (ValueError, UnicodeError) as exc:
        raise RjGammaAuthError(401, "UNAUTHENTICATED", "Invalid token encoding.") from exc

    expected_sig = hmac.new(_signing_secret(), payload_bytes, hashlib.sha256).digest()

    if not hmac.compare_digest(expected_sig, actual_sig):
        raise RjGammaAuthError(401, "UNAUTHENTICATED", "Invalid authentication signature.")

    try:
        payload = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
    except Exception as exc:
        raise RjGammaAuthError(401, "UNAUTHENTICATED", "Invalid token payload.") from exc

    if not isinstance(payload, dict) or payload.get("iss") != "rj-gamma":
        raise RjGammaAuthError(401, "UNAUTHENTICATED", "Untrusted token issuer.")

    exp = payload.get("exp")
    if type(exp) is not int or exp <= int(time.time()):
        raise RjGammaAuthError(401, "UNAUTHENTICATED", "Authentication token expired.")

    tenant_id = str(payload.get("tenant_id") or "").strip()
    actor_id = str(payload.get("actor_id") or "").strip()
    raw_roles = payload.get("roles")
    if not tenant_id or not actor_id or not isinstance(raw_roles, list):
        raise RjGammaAuthError(401, "UNAUTHENTICATED", "Incomplete authentication claims.")

    roles = tuple(str(r).strip().lower() for r in raw_roles if str(r).strip())
    return AuthenticatedPrincipal(
        tenant_id=tenant_id,
        actor_id=actor_id,
        roles=roles,
        auth_method="bearer_hmac",
    )


def _extract_verified_session_state(request: Request) -> AuthenticatedPrincipal | None:
    """Read an upstream server-verified principal set by trusted auth middleware."""
    state_principal = getattr(request.state, "auth_principal", None)
    if state_principal is None:
        return None

    user_id = getattr(state_principal, "user_id", None)
    is_admin = bool(getattr(state_principal, "is_admin", False))
    tenant_id = str(getattr(state_principal, "tenant_id", "") or user_id or "").strip()
    actor_id = str(user_id or "").strip()
    if not tenant_id or not actor_id:
        return None

    explicit_roles = getattr(state_principal, "roles", None)
    if isinstance(explicit_roles, (list, tuple)):
        roles = tuple(str(r).strip().lower() for r in explicit_roles if str(r).strip())
    else:
        roles = ("admin", "editor", "viewer") if is_admin else ("editor", "viewer")

    return AuthenticatedPrincipal(
        tenant_id=tenant_id,
        actor_id=actor_id,
        roles=roles,
        auth_method="session_state",
    )


def _enforce_tenant_and_rbac(
    principal: AuthenticatedPrincipal,
    request: Request,
    *,
    required_role: RoleTier,
    target_tenant_id: str | None,
) -> AuthenticatedPrincipal:
    """Enforce header-mismatch protection, tenant isolation, and minimum role tier."""
    # If an explicit x-tenant-id header is sent, it MUST match the verified principal tenant.
    header_tenant = (request.headers.get("x-tenant-id") or "").strip()
    if header_tenant and header_tenant != principal.tenant_id:
        raise RjGammaAuthError(
            403,
            "TENANT_HEADER_MISMATCH",
            "Requested tenant header does not match authenticated tenant.",
        )

    if target_tenant_id is not None and target_tenant_id.strip() != principal.tenant_id:
        raise RjGammaAuthError(
            403,
            "TENANT_MISMATCH",
            "Cross-tenant resource access is forbidden.",
        )

    # Empty roles MUST always fail closed with 403 FORBIDDEN_ROLE.
    if not principal.roles:
        raise RjGammaAuthError(403, "FORBIDDEN_ROLE", "Authenticated principal has no roles.")

    highest_rank = max((_ROLE_RANK.get(r, 0) for r in principal.roles), default=0)
    needed_rank = _ROLE_RANK[required_role]
    if highest_rank < needed_rank:
        raise RjGammaAuthError(
            403,
            "FORBIDDEN_ROLE",
            f"Role '{required_role}' is required for this operation.",
        )

    return principal


def authenticate_request(
    request: Request,
    *,
    required_role: RoleTier = "viewer",
    requested_tenant_id: str | None = None,
    target_tenant_id: str | None = None,
) -> AuthenticatedPrincipal:
    """Synchronous fail-closed authentication, tenant isolation, and RBAC check."""
    principal = _extract_verified_session_state(request)

    if principal is None:
        auth_header = (request.headers.get("Authorization") or "").strip()
        if auth_header.lower().startswith("bearer "):
            token = auth_header.split(" ", 1)[1].strip()
            principal = verify_signed_bearer_token(token)

    if principal is None:
        raise RjGammaAuthError(
            401,
            "UNAUTHENTICATED",
            "Valid server-verified credentials are required.",
        )

    return _enforce_tenant_and_rbac(
        principal,
        request,
        required_role=required_role,
        target_tenant_id=requested_tenant_id or target_tenant_id,
    )


async def authenticate_request_async(
    request: Request,
    session: AsyncSession | None = None,
    *,
    required_role: RoleTier = "viewer",
    requested_tenant_id: str | None = None,
    target_tenant_id: str | None = None,
    db_principal_resolver: Callable[[Request, AsyncSession], Awaitable[tuple[Any, Any]]] | None = None,
) -> AuthenticatedPrincipal:
    """Async fail-closed auth wired to RJ Gamma's real DB API keys & JWT session cookies.

    Resolution order:
    1. Trusted middleware `request.state.auth_principal` (if already resolved).
    2. Real DB session cookie (`presenton_session`) or DB API key (`sk-presenton-...`)
       via `api.v1.auth.principal.resolve_request_principal(request, session)`.
    3. HMAC-SHA256 signed Bearer token (`rjgv1.<payload>.<sig>`).
    """
    principal = _extract_verified_session_state(request)

    auth_header = (request.headers.get("Authorization") or "").strip()
    bearer_token = (
        auth_header.split(" ", 1)[1].strip()
        if auth_header.lower().startswith("bearer ")
        else ""
    )

    if principal is None and session is not None and not bearer_token.startswith("rjgv1."):
        try:
            if db_principal_resolver is not None:
                resolver = db_principal_resolver
            else:
                from api.v1.auth.principal import resolve_request_principal as resolver

            db_principal, _user = await resolver(request, session)
        except (ImportError, ModuleNotFoundError, RuntimeError, ValueError, TypeError):
            db_principal = None

        if db_principal is not None:
            roles: tuple[str, ...] = (
                ("admin", "editor", "viewer")
                if db_principal.is_admin
                else ("editor", "viewer")
            )
            principal = AuthenticatedPrincipal(
                tenant_id=str(db_principal.user_id),
                actor_id=str(db_principal.user_id),
                roles=roles,
                auth_method="db_api_key" if db_principal.method == "api_key" else "db_session_jwt",
            )

    if principal is None and bearer_token:
        principal = verify_signed_bearer_token(bearer_token)

    if principal is None:
        raise RjGammaAuthError(
            401,
            "UNAUTHENTICATED",
            "Valid server-verified credentials are required.",
        )

    return _enforce_tenant_and_rbac(
        principal,
        request,
        required_role=required_role,
        target_tenant_id=requested_tenant_id or target_tenant_id,
    )
