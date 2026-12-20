"""Layer 2 production domain engine for R30-F12 (Typed MCP Server & Tool-Schema Contract)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f12_mcp_server import (
    RjGammaMcpToolInvocationF12,
    RjGammaMcpToolSchemaF12,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "contracts.mcp.gateway.v1"
EVENT_TYPE = "com.atelier.r30.typed_mcp_server_tool_schema_contract.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/typed-mcp-server-tool-schema-contract"
CAPABILITY_TOKEN_PREFIX = "r22cap1"

F12_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F12_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(failure_threshold=5, window_seconds=30.0)


@dataclass(frozen=True)
class McpToolSpec:
    tool_name: str
    description: str
    required_capability: str
    high_risk: bool
    input_schema: dict[str, Any]

    @property
    def schema_digest(self) -> str:
        canonical = json.dumps(self.input_schema, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(canonical).hexdigest()


TOOL_REGISTRY: dict[str, McpToolSpec] = {
    "slides.read_outline": McpToolSpec(
        tool_name="slides.read_outline",
        description="Read structured slide outline for a presentation deck.",
        required_capability="mcp:slides:read",
        high_risk=False,
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["deck_id"],
            "properties": {
                "deck_id": {"type": "string"},
                "include_notes": {"type": "boolean"},
            },
        },
    ),
    "slides.export_pdf": McpToolSpec(
        tool_name="slides.export_pdf",
        description="Render a presentation deck as a PDF artifact.",
        required_capability="mcp:slides:export",
        high_risk=False,
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["deck_id"],
            "properties": {
                "deck_id": {"type": "string"},
                "dpi": {"type": "integer"},
                "grayscale": {"type": "boolean"},
            },
        },
    ),
    "slides.update_metadata": McpToolSpec(
        tool_name="slides.update_metadata",
        description="Update mutable metadata fields on a deck.",
        required_capability="mcp:slides:write",
        high_risk=False,
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["deck_id", "title"],
            "properties": {
                "deck_id": {"type": "string"},
                "title": {"type": "string"},
                "tags": {"type": "array"},
            },
        },
    ),
    "workspace.delete_deck": McpToolSpec(
        tool_name="workspace.delete_deck",
        description="Destructive removal of a deck (requires HITL approval).",
        required_capability="mcp:workspace:delete",
        high_risk=True,
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["deck_id", "reason"],
            "properties": {
                "deck_id": {"type": "string"},
                "reason": {"type": "string"},
                "hard_delete": {"type": "boolean"},
            },
        },
    ),
    "workspace.bulk_revoke_shares": McpToolSpec(
        tool_name="workspace.bulk_revoke_shares",
        description="High-risk bulk revocation of external deck shares (requires HITL approval).",
        required_capability="mcp:workspace:admin",
        high_risk=True,
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["resource_ids"],
            "properties": {
                "resource_ids": {"type": "array"},
                "notify_users": {"type": "boolean"},
            },
        },
    ),
}

_ALLOWED_HITL_TRANSITIONS: dict[tuple[str, str], str] = {
    ("PENDING_APPROVAL", "approve"): "APPROVED",
    ("PENDING_APPROVAL", "reject"): "REJECTED",
    ("APPROVED", "execute"): "EXECUTED",
}


class F12DomainError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class McpInvokeRequest(BaseModel):
    tool_name: str = Field(..., min_length=3, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)
    capability_token: str | None = Field(default=None, max_length=2048)
    rationale: str | None = Field(default=None, max_length=500)

    @field_validator("tool_name")
    @classmethod
    def _clean_tool_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("tool_name cannot be blank")
        return cleaned


class McpInvocationPatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    rationale: str | None = Field(default=None, max_length=500)
    reviewer_note: str | None = Field(default=None, max_length=500)


class McpApprovalDecisionRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    decision: Literal["approve", "reject", "execute"]
    reviewer_note: str | None = Field(default=None, max_length=500)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


def issue_capability_token(
    *,
    tenant_id: str,
    actor_id: str,
    scopes: list[str] | tuple[str, ...],
    ttl_seconds: int = 3600,
) -> str:
    """Issue an HMAC-SHA256 signed R22 capability token."""
    payload = {
        "tenant_id": tenant_id,
        "actor_id": actor_id,
        "scopes": sorted({s.strip() for s in scopes if s.strip()}),
        "exp": int(time.time()) + ttl_seconds,
    }
    encoded = _b64url_encode(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    sig = hmac.new(get_validated_signing_secret(), encoded.encode(), hashlib.sha256).digest()
    return f"{CAPABILITY_TOKEN_PREFIX}.{encoded}.{_b64url_encode(sig)}"


def _scope_matches(granted_scopes: list[str], required_scope: str) -> bool:
    for granted in granted_scopes:
        if granted in {"*", required_scope}:
            return True
        if granted.endswith(":*") and required_scope.startswith(granted[:-1]):
            return True
    return False


def verify_capability_token(
    *,
    token: str | None,
    tenant_id: str,
    required_scope: str,
) -> dict[str, Any]:
    """Verify R22 HMAC-SHA256 capability token and enforce required scope."""
    raw = (token or "").strip()
    if not raw:
        raise F12DomainError(
            "R30_CAPABILITY_TOKEN_MISSING",
            f"R22 capability token with scope '{required_scope}' is required.",
            http_status=403,
            details={"required_capability": required_scope},
        )
    parts = raw.split(".")
    if len(parts) != 3 or parts[0] != CAPABILITY_TOKEN_PREFIX:
        raise F12DomainError(
            "R30_CAPABILITY_TOKEN_INVALID",
            "Malformed R22 capability token.",
            http_status=403,
        )
    encoded_payload, encoded_sig = parts[1], parts[2]
    expected_sig = hmac.new(
        get_validated_signing_secret(),
        encoded_payload.encode(),
        hashlib.sha256,
    ).digest()
    try:
        actual_sig = _b64url_decode(encoded_sig)
    except Exception as exc:
        raise F12DomainError(
            "R30_CAPABILITY_TOKEN_INVALID",
            "Invalid R22 capability token signature encoding.",
            http_status=403,
        ) from exc

    if not hmac.compare_digest(expected_sig, actual_sig):
        raise F12DomainError(
            "R30_CAPABILITY_SIGNATURE_INVALID",
            "R22 capability token signature verification failed.",
            http_status=403,
        )

    try:
        claims = json.loads(_b64url_decode(encoded_payload).decode())
    except Exception as exc:
        raise F12DomainError(
            "R30_CAPABILITY_TOKEN_INVALID",
            "Invalid R22 capability token payload.",
            http_status=403,
        ) from exc

    exp = claims.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        raise F12DomainError(
            "R30_CAPABILITY_TOKEN_EXPIRED",
            "R22 capability token has expired.",
            http_status=403,
        )
    if str(claims.get("tenant_id") or "").strip() != tenant_id:
        raise F12DomainError(
            "R30_CAPABILITY_TENANT_MISMATCH",
            "R22 capability token does not belong to authenticated tenant.",
            http_status=403,
        )
    raw_scopes = claims.get("scopes")
    if not isinstance(raw_scopes, list):
        raise F12DomainError(
            "R30_CAPABILITY_TOKEN_INVALID",
            "R22 capability token scopes claim must be a list.",
            http_status=403,
        )
    granted_scopes = [str(s).strip() for s in raw_scopes if str(s).strip()]
    if not _scope_matches(granted_scopes, required_scope):
        raise F12DomainError(
            "R30_CAPABILITY_SCOPE_DENIED",
            f"Capability token lacks required scope '{required_scope}'.",
            http_status=403,
            details={"required_capability": required_scope, "granted_scopes": granted_scopes},
        )
    return {"actor_id": str(claims.get("actor_id") or ""), "granted_scopes": granted_scopes, "exp": exp}


def _matches_json_type(value: Any, expected_type: str) -> bool:
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    return False


def validate_tool_params(spec: McpToolSpec, params: dict[str, Any]) -> None:
    """Strictly validate tool invocation parameters against JSON-Schema contract."""
    schema = spec.input_schema
    properties: dict[str, Any] = schema.get("properties", {})
    required: list[str] = schema.get("required", [])
    additional_allowed = bool(schema.get("additionalProperties", False))

    if not additional_allowed:
        unknown = sorted(k for k in params if k not in properties)
        if unknown:
            raise F12DomainError(
                "R30_SCHEMA_UNKNOWN_FIELD",
                f"Unknown parameter(s) rejected by strict schema for '{spec.tool_name}': {', '.join(unknown)}.",
                http_status=422,
                details={"tool_name": spec.tool_name, "unknown_fields": unknown},
            )

    missing = [k for k in required if k not in params or params[k] is None]
    if missing:
        raise F12DomainError(
            "R30_SCHEMA_MISSING_REQUIRED",
            f"Missing required parameter(s) for '{spec.tool_name}': {', '.join(missing)}.",
            http_status=422,
            details={"tool_name": spec.tool_name, "missing_fields": missing},
        )

    type_errors: list[dict[str, str]] = []
    for key, val in params.items():
        if key not in properties:
            continue
        expected_type = str(properties[key].get("type", ""))
        if not _matches_json_type(val, expected_type):
            type_errors.append(
                {"field": key, "expected_type": expected_type, "actual_type": type(val).__name__}
            )
    if type_errors:
        raise F12DomainError(
            "R30_SCHEMA_TYPE_MISMATCH",
            f"Parameter type validation failed for '{spec.tool_name}'.",
            http_status=422,
            details={"tool_name": spec.tool_name, "type_errors": type_errors},
        )


def _compute_audit_checksum(
    tenant_id: str,
    invocation_id: str,
    version: int,
    status: str,
    approval_state: str,
    payload: dict[str, Any],
) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {
            "tenant_id": tenant_id,
            "invocation_id": invocation_id,
            "version": version,
            "status": status,
            "approval_state": approval_state,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaMcpToolInvocationF12) -> bool:
    expected = _compute_audit_checksum(
        row.tenant_id,
        row.id,
        row.version,
        row.status,
        row.approval_state,
        json.loads(row.payload_json),
    )
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: McpInvokeRequest) -> str:
    canonical = json.dumps(
        {"tool_name": req.tool_name, "parameters": req.parameters, "rationale": req.rationale},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


class TypedMcpGatewayService:
    def __init__(self) -> None:
        self._degraded_tenants: set[str] = set()

    def set_degraded_mode(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def _is_degraded(self, tenant_id: str, force_degraded: bool) -> bool:
        return force_degraded or tenant_id in self._degraded_tenants or F12_CIRCUIT_BREAKER.is_open(tenant_id)

    def _serialize(
        self,
        row: RjGammaMcpToolInvocationF12,
        schema_row: RjGammaMcpToolSchemaF12 | None = None,
    ) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        data: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "resource_id": row.id,
            "invocation_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "tool_name": row.tool_name,
            "approval_state": row.approval_state,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            **payload,
        }
        if schema_row is not None:
            data["schema_snapshot"] = {
                "id": schema_row.id,
                "invocation_id": schema_row.invocation_id,
                "tool_name": schema_row.tool_name,
                "schema_digest": schema_row.schema_digest,
                "required_capability": schema_row.required_capability,
                "created_at": schema_row.created_at,
            }
        return data

    async def invoke_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: McpInvokeRequest,
        header_capability_token: str | None = None,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        req_hash = _request_hash(req)
        existing = (
            await session.execute(
                select(RjGammaMcpToolInvocationF12).where(
                    RjGammaMcpToolInvocationF12.tenant_id == tenant_id,
                    RjGammaMcpToolInvocationF12.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F12DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with different MCP invocation payload.",
                    http_status=409,
                )
            schema_row = (
                await session.execute(
                    select(RjGammaMcpToolSchemaF12).where(
                        RjGammaMcpToolSchemaF12.invocation_id == existing.id,
                        RjGammaMcpToolSchemaF12.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            return self._serialize(existing, schema_row), False

        t0 = time.perf_counter()
        spec = TOOL_REGISTRY.get(req.tool_name)
        if spec is None:
            raise F12DomainError(
                "R30_UNKNOWN_TOOL",
                f"Tool '{req.tool_name}' is not registered in the typed MCP contract.",
                http_status=422,
                details={"registered_tools": sorted(TOOL_REGISTRY.keys())},
            )

        validate_tool_params(spec, req.parameters)

        cap_token = header_capability_token or req.capability_token
        cap_claims = verify_capability_token(
            token=cap_token,
            tenant_id=tenant_id,
            required_scope=spec.required_capability,
        )

        degraded = self._is_degraded(tenant_id, force_degraded)
        if degraded:
            approval_state = "PENDING_APPROVAL"
            status = "DEGRADED_QUEUED"
        elif spec.high_risk:
            approval_state = "PENDING_APPROVAL"
            status = "PENDING_APPROVAL"
        else:
            approval_state = "NOT_REQUIRED"
            status = "EXECUTED"

        policy_overhead_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        invocation_id = f"f12_{uuid.uuid4().hex[:16]}"
        schema_id = f"f12_sch_{uuid.uuid4().hex[:14]}"
        now = _utc_now()
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=invocation_id,
            tenant_id=tenant_id,
            data={
                "tool_name": spec.tool_name,
                "approval_state": approval_state,
                "status": status,
                "high_risk": spec.high_risk,
                "required_capability": spec.required_capability,
            },
        )
        payload: dict[str, Any] = {
            "parameters": req.parameters,
            "rationale": req.rationale,
            "reviewer_note": None,
            "high_risk": spec.high_risk,
            "required_capability": spec.required_capability,
            "schema_digest": spec.schema_digest,
            "capability_verified": True,
            "capability_actor_id": cap_claims["actor_id"],
            "invoked_by": actor_id,
            "policy_overhead_ms": policy_overhead_ms,
            "sla_within_8ms_p99": policy_overhead_ms < 8.0,
            "degraded_fallback": degraded,
            "execution_result": (
                {"ok": True, "mode": "immediate", "tool_name": spec.tool_name}
                if status == "EXECUTED"
                else None
            ),
            "history": [
                {
                    "action": "INVOKED",
                    "actor_id": actor_id,
                    "status": status,
                    "approval_state": approval_state,
                    "at": now,
                }
            ],
            "cloudevent": cloudevent,
        }
        row = RjGammaMcpToolInvocationF12(
            id=invocation_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=status,
            version=1,
            tool_name=spec.tool_name,
            approval_state=approval_state,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(
                tenant_id, invocation_id, 1, status, approval_state, payload
            ),
            created_at=now,
            updated_at=now,
        )
        schema_row = RjGammaMcpToolSchemaF12(
            id=schema_id,
            invocation_id=invocation_id,
            tenant_id=tenant_id,
            tool_name=spec.tool_name,
            schema_digest=spec.schema_digest,
            required_capability=spec.required_capability,
            created_at=now,
        )
        session.add(row)
        session.add(schema_row)
        await session.commit()
        return self._serialize(row, schema_row), True

    async def list_invocations(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        limit: int = 50,
    ) -> dict[str, Any]:
        rows = (
            await session.execute(
                select(RjGammaMcpToolInvocationF12)
                .where(RjGammaMcpToolInvocationF12.tenant_id == tenant_id)
                .order_by(RjGammaMcpToolInvocationF12.created_at.desc())
                .limit(max(1, min(limit, 100)))
            )
        ).scalars().all()
        items = [self._serialize(row) for row in rows]
        return {
            "schema_version": SCHEMA_VERSION,
            "tenant_id": tenant_id,
            "count": len(items),
            "items": items,
        }

    async def get_invocation(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        invocation_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaMcpToolInvocationF12).where(
                    RjGammaMcpToolInvocationF12.id == invocation_id,
                    RjGammaMcpToolInvocationF12.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F12DomainError("R30_NOT_FOUND", "MCP tool invocation not found.", http_status=404)
        schema_row = (
            await session.execute(
                select(RjGammaMcpToolSchemaF12).where(
                    RjGammaMcpToolSchemaF12.invocation_id == row.id,
                    RjGammaMcpToolSchemaF12.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        return self._serialize(row, schema_row)

    async def patch_invocation(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        invocation_id: str,
        req: McpInvocationPatchRequest,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaMcpToolInvocationF12).where(
                    RjGammaMcpToolInvocationF12.id == invocation_id,
                    RjGammaMcpToolInvocationF12.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F12DomainError("R30_NOT_FOUND", "MCP tool invocation not found.", http_status=404)
        if row.version != req.expected_version:
            raise F12DomainError(
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
                http_status=409,
            )
        payload = json.loads(row.payload_json)
        if req.rationale is not None:
            payload["rationale"] = req.rationale
        if req.reviewer_note is not None:
            payload["reviewer_note"] = req.reviewer_note
        now = _utc_now()
        payload.setdefault("history", []).append(
            {
                "action": "PATCHED",
                "actor_id": actor_id,
                "status": row.status,
                "approval_state": row.approval_state,
                "at": now,
            }
        )
        row.version += 1
        row.updated_at = now
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id, row.id, row.version, row.status, row.approval_state, payload
        )
        await session.commit()
        return self._serialize(row)

    async def transition_approval(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        invocation_id: str,
        req: McpApprovalDecisionRequest,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaMcpToolInvocationF12).where(
                    RjGammaMcpToolInvocationF12.id == invocation_id,
                    RjGammaMcpToolInvocationF12.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F12DomainError("R30_NOT_FOUND", "MCP tool invocation not found.", http_status=404)
        if row.version != req.expected_version:
            raise F12DomainError(
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
                http_status=409,
            )
        next_state = _ALLOWED_HITL_TRANSITIONS.get((row.approval_state, req.decision))
        if next_state is None:
            raise F12DomainError(
                "R30_INVALID_APPROVAL_TRANSITION",
                f"Cannot apply decision '{req.decision}' from approval_state '{row.approval_state}'.",
                http_status=409,
                details={"current_approval_state": row.approval_state, "decision": req.decision},
            )
        payload = json.loads(row.payload_json)
        if req.reviewer_note is not None:
            payload["reviewer_note"] = req.reviewer_note
        now = _utc_now()
        row.approval_state = next_state
        row.status = next_state
        row.version += 1
        row.updated_at = now
        if next_state == "EXECUTED":
            payload["execution_result"] = {
                "ok": True,
                "mode": "hitl_approved",
                "tool_name": row.tool_name,
                "executed_by": actor_id,
            }
        payload.setdefault("history", []).append(
            {
                "action": req.decision.upper(),
                "actor_id": actor_id,
                "status": row.status,
                "approval_state": row.approval_state,
                "at": now,
            }
        )
        payload["cloudevent"] = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=row.id,
            tenant_id=row.tenant_id,
            data={
                "tool_name": row.tool_name,
                "approval_state": row.approval_state,
                "status": row.status,
                "high_risk": bool(payload.get("high_risk", False)),
                "required_capability": str(payload.get("required_capability", "")),
            },
        )
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id, row.id, row.version, row.status, row.approval_state, payload
        )
        await session.commit()
        return self._serialize(row)

    async def delete_invocation(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        invocation_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaMcpToolInvocationF12).where(
                    RjGammaMcpToolInvocationF12.id == invocation_id,
                    RjGammaMcpToolInvocationF12.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F12DomainError("R30_NOT_FOUND", "MCP tool invocation not found.", http_status=404)
        child_result = await session.execute(
            delete(RjGammaMcpToolSchemaF12).where(
                RjGammaMcpToolSchemaF12.invocation_id == invocation_id,
                RjGammaMcpToolSchemaF12.tenant_id == tenant_id,
            )
        )
        deleted_schemas = int(child_result.rowcount or 0)
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "resource_id": invocation_id,
            "tenant_id": tenant_id,
            "deleted": True,
            "deleted_schema_snapshots": deleted_schemas,
        }
