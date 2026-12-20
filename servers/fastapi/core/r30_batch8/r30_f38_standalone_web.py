"""Layer 2 production domain engine for R30-F38 (Standalone Web Application)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f38_standalone_web import (
    RjGammaStandaloneWebShellF38,
    RjGammaWebOnboardingStepF38,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "internal.core.v1"
CONTRACT_ID = "contracts.ui.webshell.npm.v1"
EVENT_TYPE = "com.atelier.r30.standalone_web_application.v1"
ONBOARDING_TARGET_SECONDS = 120

_ROLE_RANK: dict[str, int] = {
    "viewer": 1,
    "editor": 2,
    "admin": 3,
}

ROUTE_REGISTRY: tuple[dict[str, Any], ...] = (
    {
        "route": "/decks",
        "label": "Decks Workspace",
        "shortcut": "Cmd/Ctrl+1",
        "min_role": "viewer",
        "description": "Browse, filter, and organize presentations.",
    },
    {
        "route": "/editor/:id",
        "label": "Slide Editor",
        "shortcut": "Cmd/Ctrl+2",
        "min_role": "editor",
        "description": "Edit deck slides, layouts, and content blocks.",
    },
    {
        "route": "/present/:id",
        "label": "Presenter Mode",
        "shortcut": "Cmd/Ctrl+3",
        "min_role": "viewer",
        "description": "Launch full-screen presentation playback.",
    },
    {
        "route": "/brands",
        "label": "Brand Kits",
        "shortcut": "Cmd/Ctrl+4",
        "min_role": "editor",
        "description": "Manage W3C DTCG themes, palettes, and typography.",
    },
    {
        "route": "/library",
        "label": "Template Library",
        "shortcut": "Cmd/Ctrl+5",
        "min_role": "viewer",
        "description": "Discover reusable layouts and starter decks.",
    },
)

ALLOWED_ROUTES: frozenset[str] = frozenset(entry["route"] for entry in ROUTE_REGISTRY)

COMMAND_PALETTE_MANIFEST: tuple[dict[str, Any], ...] = (
    {
        "command_id": "nav.decks",
        "title": "Go to Decks",
        "route": "/decks",
        "shortcut": "Cmd/Ctrl+K > D",
        "min_role": "viewer",
        "category": "navigation",
    },
    {
        "command_id": "nav.editor",
        "title": "Open Slide Editor",
        "route": "/editor/:id",
        "shortcut": "Cmd/Ctrl+K > E",
        "min_role": "editor",
        "category": "navigation",
    },
    {
        "command_id": "nav.present",
        "title": "Start Presenter Mode",
        "route": "/present/:id",
        "shortcut": "Cmd/Ctrl+K > P",
        "min_role": "viewer",
        "category": "navigation",
    },
    {
        "command_id": "nav.brands",
        "title": "Manage Brand Kits",
        "route": "/brands",
        "shortcut": "Cmd/Ctrl+K > B",
        "min_role": "editor",
        "category": "design_system",
    },
    {
        "command_id": "nav.library",
        "title": "Open Template Library",
        "route": "/library",
        "shortcut": "Cmd/Ctrl+K > L",
        "min_role": "viewer",
        "category": "navigation",
    },
)

DEFAULT_ONBOARDING_STEPS: tuple[dict[str, Any], ...] = (
    {"step_key": "create_workspace", "label": "Configure workspace shell", "est_seconds": 20},
    {"step_key": "connect_brand", "label": "Select W3C DTCG brand kit", "est_seconds": 25},
    {"step_key": "create_first_deck", "label": "Create first deck", "est_seconds": 30},
    {"step_key": "preview_present", "label": "Launch presenter preview", "est_seconds": 20},
    {"step_key": "verify_command_palette", "label": "Run Cmd/Ctrl+K palette", "est_seconds": 15},
)

ALLOWED_ONBOARDING_STEPS: frozenset[str] = frozenset(s["step_key"] for s in DEFAULT_ONBOARDING_STEPS)

DTCG_TOKEN_DEFAULTS: dict[str, Any] = {
    "spec": "w3c-dtcg-2025",
    "color": {
        "surface": {"$value": "#FFFFFF", "$type": "color"},
        "ink": {"$value": "#0F172A", "$type": "color"},
        "accent": {"$value": "#4F46E5", "$type": "color"},
    },
    "typography": {
        "fontFamily": {"$value": "Inter, system-ui, sans-serif", "$type": "fontFamily"},
    },
}


class F38DomainError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _signing_secret() -> bytes:
    env_mode = (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or os.getenv("ENV") or "").strip().lower()
    raw = os.getenv("RJ_GAMMA_SIGNING_SECRET") or os.getenv("RJ_GAMMA_AUTH_SECRET")
    if raw and len(raw.strip()) >= 16:
        return raw.strip().encode("utf-8")
    if env_mode == "production":
        raise F38DomainError(500, "R30_F38_SECRET_UNCONFIGURED", "RJ_GAMMA_SIGNING_SECRET is required in production.")
    return b"rj-gamma-dev-nonprod-f38-key-32b"


def compute_hmac_checksum(tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(expected: str, tenant_id: str, idempotency_key: str, status: str, payload_hash: str) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
    return hmac.compare_digest(expected, actual)


class TenantCircuitBreaker:
    def __init__(self, threshold: int = 5, window_seconds: float = 30.0) -> None:
        self.threshold = threshold
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        q = self._failures[tenant_id]
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        return q

    def is_open(self, tenant_id: str) -> bool:
        return len(self._prune(tenant_id, time.monotonic())) >= self.threshold

    def record_failure(self, tenant_id: str) -> None:
        now = time.monotonic()
        q = self._prune(tenant_id, now)
        q.append(now)

    def reset(self, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._failures.clear()
        else:
            self._failures.pop(tenant_id, None)


class TenantTokenBucketLimiter:
    def __init__(self, capacity: int = 60, refill_per_sec: float = 30.0) -> None:
        self.capacity = float(capacity)
        self.refill_per_sec = refill_per_sec
        self._state: dict[str, tuple[float, float]] = {}

    def allow(self, tenant_id: str) -> bool:
        now = time.monotonic()
        tokens, last = self._state.get(tenant_id, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.refill_per_sec)
        if tokens < 1.0:
            self._state[tenant_id] = (tokens, now)
            return False
        self._state[tenant_id] = (tokens - 1.0, now)
        return True

    def reset(self) -> None:
        self._state.clear()


F38_CIRCUIT_BREAKER = TenantCircuitBreaker()
F38_RATE_LIMITER = TenantTokenBucketLimiter()


class WebShellCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_name: str = Field(min_length=2, max_length=256)
    active_route: str = Field(default="/decks", min_length=1, max_length=128)
    dtcg_theme_version: str = Field(default="1.0.0", min_length=1, max_length=32)
    wcag_aa_verified: bool = Field(default=True)


class WebShellPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    workspace_name: str | None = Field(default=None, min_length=2, max_length=256)
    active_route: str | None = Field(default=None, min_length=1, max_length=128)
    dtcg_theme_version: str | None = Field(default=None, min_length=1, max_length=32)
    status: Literal["ACTIVE", "READY", "MAINTENANCE", "ARCHIVED"] | None = None
    wcag_aa_verified: bool | None = None


class CompleteOnboardingStepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_key: str = Field(min_length=1, max_length=64)
    expected_version: int | None = Field(default=None, ge=1)


def _validate_route(route: str) -> str:
    cleaned = route.strip()
    if cleaned not in ALLOWED_ROUTES:
        raise F38DomainError(
            400,
            "R30_F38_INVALID_ROUTE",
            f"Route '{cleaned}' is not in the standalone web shell route registry.",
            {"allowed_routes": sorted(ALLOWED_ROUTES)},
        )
    return cleaned


def _validate_step_key(step_key: str) -> str:
    cleaned = step_key.strip()
    if cleaned not in ALLOWED_ONBOARDING_STEPS:
        raise F38DomainError(
            400,
            "R30_F38_INVALID_STEP",
            f"Onboarding step '{cleaned}' is not recognized.",
            {"allowed_steps": sorted(ALLOWED_ONBOARDING_STEPS)},
        )
    return cleaned


def _principal_highest_rank(roles: tuple[str, ...]) -> int:
    return max((_ROLE_RANK.get(r, 0) for r in roles), default=0)


def filter_command_palette(roles: tuple[str, ...]) -> list[dict[str, Any]]:
    rank = _principal_highest_rank(roles)
    return [cmd for cmd in COMMAND_PALETTE_MANIFEST if rank >= _ROLE_RANK.get(cmd["min_role"], 99)]


def build_cloudevent(event_id: str, tenant_id: str, subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f38",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _compute_onboarding_pct(steps: list[RjGammaWebOnboardingStepF38]) -> float:
    if not steps:
        return 0.0
    completed_count = sum(1 for st in steps if st.completed)
    return round((completed_count / len(steps)) * 100.0, 2)


def _serialize_shell(
    shell: RjGammaStandaloneWebShellF38,
    steps: list[RjGammaWebOnboardingStepF38],
) -> dict[str, Any]:
    ordered_steps = sorted(steps, key=lambda x: x.step_key)
    completed_steps = sum(1 for s in ordered_steps if s.completed)
    return {
        "schema_version": SCHEMA_VERSION,
        "contract_id": CONTRACT_ID,
        "id": shell.id,
        "shell_id": shell.id,
        "tenant_id": shell.tenant_id,
        "status": shell.status,
        "version": shell.version,
        "workspace_name": shell.workspace_name,
        "active_route": shell.active_route,
        "dtcg_theme_version": shell.dtcg_theme_version,
        "dtcg_tokens": DTCG_TOKEN_DEFAULTS,
        "onboarding_completed_pct": shell.onboarding_completed_pct,
        "onboarding_target_seconds": ONBOARDING_TARGET_SECONDS,
        "wcag_aa_verified": shell.wcag_aa_verified,
        "routes": list(ROUTE_REGISTRY),
        "onboarding_steps": [
            {
                "id": st.id,
                "step_key": st.step_key,
                "completed": st.completed,
                "created_at": st.created_at,
            }
            for st in ordered_steps
        ],
        "onboarding_summary": {
            "completed": completed_steps,
            "total": len(ordered_steps),
            "target_seconds": ONBOARDING_TARGET_SECONDS,
        },
        "audit_checksum": shell.audit_checksum,
        "degraded_fallback_used": shell.degraded_fallback_used,
        "cloudevent": build_cloudevent(
            f"evt-{shell.id}-v{shell.version}",
            shell.tenant_id,
            shell.id,
            {
                "shell_id": shell.id,
                "status": shell.status,
                "active_route": shell.active_route,
                "onboarding_completed_pct": shell.onboarding_completed_pct,
            },
        ),
        "created_at": shell.created_at,
        "updated_at": shell.updated_at,
    }


class StandaloneWebApplicationService:
    async def create_shell(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: WebShellCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F38_RATE_LIMITER.allow(tenant_id):
            raise F38DomainError(429, "R30_F38_RATE_LIMITED", "Per-tenant standalone web rate limit exceeded.")

        active_route = _validate_route(req.active_route)

        existing = (
            await session.execute(
                select(RjGammaStandaloneWebShellF38).where(
                    RjGammaStandaloneWebShellF38.tenant_id == tenant_id,
                    RjGammaStandaloneWebShellF38.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            steps = (
                await session.execute(
                    select(RjGammaWebOnboardingStepF38).where(
                        RjGammaWebOnboardingStepF38.tenant_id == tenant_id,
                        RjGammaWebOnboardingStepF38.shell_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_shell(existing, list(steps)), False

        degraded = F38_CIRCUIT_BREAKER.is_open(tenant_id)
        effective_route = "/decks" if degraded else active_route
        effective_status = "ACTIVE"

        canonical = json.dumps(req.model_dump(), sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, effective_status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        shell_id = f"web-{uuid.uuid4().hex[:12]}"

        shell = RjGammaStandaloneWebShellF38(
            id=shell_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=effective_status,
            version=1,
            workspace_name=req.workspace_name.strip(),
            active_route=effective_route,
            dtcg_theme_version=req.dtcg_theme_version.strip(),
            onboarding_completed_pct=0.0,
            wcag_aa_verified=req.wcag_aa_verified,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(shell)

        orm_steps: list[RjGammaWebOnboardingStepF38] = []
        for idx, step_meta in enumerate(DEFAULT_ONBOARDING_STEPS):
            step = RjGammaWebOnboardingStepF38(
                id=f"wst-{shell_id}-{idx}",
                shell_id=shell_id,
                tenant_id=tenant_id,
                step_key=step_meta["step_key"],
                completed=False,
                created_at=now_iso,
            )
            session.add(step)
            orm_steps.append(step)

        await session.commit()
        return _serialize_shell(shell, orm_steps), True

    async def list_shells(self, session: AsyncSession, *, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaStandaloneWebShellF38).where(
                    RjGammaStandaloneWebShellF38.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        if not rows:
            return []
        steps_rows = (
            await session.execute(
                select(RjGammaWebOnboardingStepF38).where(
                    RjGammaWebOnboardingStepF38.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        steps_by_shell: dict[str, list[RjGammaWebOnboardingStepF38]] = defaultdict(list)
        for st in steps_rows:
            steps_by_shell[st.shell_id].append(st)
        return [_serialize_shell(r, steps_by_shell.get(r.id, [])) for r in rows]

    async def get_shell(self, session: AsyncSession, *, tenant_id: str, shell_id: str) -> dict[str, Any]:
        shell = (
            await session.execute(
                select(RjGammaStandaloneWebShellF38).where(
                    RjGammaStandaloneWebShellF38.id == shell_id,
                    RjGammaStandaloneWebShellF38.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shell is None:
            raise F38DomainError(404, "R30_F38_NOT_FOUND", f"Web shell '{shell_id}' not found.")
        steps = (
            await session.execute(
                select(RjGammaWebOnboardingStepF38).where(
                    RjGammaWebOnboardingStepF38.tenant_id == tenant_id,
                    RjGammaWebOnboardingStepF38.shell_id == shell_id,
                )
            )
        ).scalars().all()
        return _serialize_shell(shell, list(steps))

    async def patch_shell(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        shell_id: str,
        req: WebShellPatchRequest,
    ) -> dict[str, Any]:
        shell = (
            await session.execute(
                select(RjGammaStandaloneWebShellF38).where(
                    RjGammaStandaloneWebShellF38.id == shell_id,
                    RjGammaStandaloneWebShellF38.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shell is None:
            raise F38DomainError(404, "R30_F38_NOT_FOUND", f"Web shell '{shell_id}' not found.")
        if shell.version != req.expected_version:
            raise F38DomainError(
                409,
                "R30_F38_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {shell.version}.",
            )
        if req.workspace_name is not None:
            shell.workspace_name = req.workspace_name.strip()
        if req.active_route is not None:
            shell.active_route = _validate_route(req.active_route)
        if req.dtcg_theme_version is not None:
            shell.dtcg_theme_version = req.dtcg_theme_version.strip()
        if req.status is not None:
            shell.status = req.status
        if req.wcag_aa_verified is not None:
            shell.wcag_aa_verified = req.wcag_aa_verified
        shell.version += 1
        shell.updated_at = datetime.now(UTC).isoformat()
        shell.audit_checksum = compute_hmac_checksum(
            tenant_id, shell.idempotency_key, shell.status, shell.payload_hash
        )
        session.add(shell)
        await session.commit()
        return await self.get_shell(session, tenant_id=tenant_id, shell_id=shell_id)

    async def complete_step(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        shell_id: str,
        req: CompleteOnboardingStepRequest,
    ) -> dict[str, Any]:
        step_key = _validate_step_key(req.step_key)
        shell = (
            await session.execute(
                select(RjGammaStandaloneWebShellF38).where(
                    RjGammaStandaloneWebShellF38.id == shell_id,
                    RjGammaStandaloneWebShellF38.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shell is None:
            raise F38DomainError(404, "R30_F38_NOT_FOUND", f"Web shell '{shell_id}' not found.")
        if req.expected_version is not None and shell.version != req.expected_version:
            raise F38DomainError(
                409,
                "R30_F38_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {shell.version}.",
            )

        steps = list(
            (
                await session.execute(
                    select(RjGammaWebOnboardingStepF38).where(
                        RjGammaWebOnboardingStepF38.tenant_id == tenant_id,
                        RjGammaWebOnboardingStepF38.shell_id == shell_id,
                    )
                )
            ).scalars().all()
        )
        target_step = next((s for s in steps if s.step_key == step_key), None)
        if target_step is None:
            raise F38DomainError(
                404,
                "R30_F38_STEP_NOT_FOUND",
                f"Onboarding step '{step_key}' not found on shell '{shell_id}'.",
            )

        target_step.completed = True
        session.add(target_step)
        shell.onboarding_completed_pct = _compute_onboarding_pct(steps)
        if shell.onboarding_completed_pct >= 100.0 and shell.status == "ACTIVE":
            shell.status = "READY"
        shell.version += 1
        shell.updated_at = datetime.now(UTC).isoformat()
        shell.audit_checksum = compute_hmac_checksum(
            tenant_id, shell.idempotency_key, shell.status, shell.payload_hash
        )
        session.add(shell)
        await session.commit()
        return _serialize_shell(shell, steps)

    async def get_command_palette(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        shell_id: str,
        roles: tuple[str, ...],
    ) -> dict[str, Any]:
        shell = (
            await session.execute(
                select(RjGammaStandaloneWebShellF38).where(
                    RjGammaStandaloneWebShellF38.id == shell_id,
                    RjGammaStandaloneWebShellF38.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shell is None:
            raise F38DomainError(404, "R30_F38_NOT_FOUND", f"Web shell '{shell_id}' not found.")
        commands = filter_command_palette(roles)
        return {
            "schema_version": SCHEMA_VERSION,
            "contract_id": CONTRACT_ID,
            "shell_id": shell.id,
            "active_route": shell.active_route,
            "shortcut": "Cmd/Ctrl+K",
            "commands": commands,
            "total": len(commands),
        }

    async def delete_shell(self, session: AsyncSession, *, tenant_id: str, shell_id: str) -> dict[str, Any]:
        shell = (
            await session.execute(
                select(RjGammaStandaloneWebShellF38).where(
                    RjGammaStandaloneWebShellF38.id == shell_id,
                    RjGammaStandaloneWebShellF38.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if shell is None:
            raise F38DomainError(404, "R30_F38_NOT_FOUND", f"Web shell '{shell_id}' not found.")
        await session.execute(
            delete(RjGammaWebOnboardingStepF38).where(
                RjGammaWebOnboardingStepF38.tenant_id == tenant_id,
                RjGammaWebOnboardingStepF38.shell_id == shell_id,
            )
        )
        await session.delete(shell)
        await session.commit()
        return {"deleted": True, "shell_id": shell_id, "schema_version": SCHEMA_VERSION}
