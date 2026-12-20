"""Layer 2 core domain service for R30-F27 (SSO SAML/OIDC, SCIM & Immutable Audit Log).

Implements:
- Real SAML 2.0 and OIDC issuer/config validation (strict HTTPS, non-loopback host).
- Atomic SCIM 2.0 group-to-ReBAC tuple mapper (`group -> role:relation#member`).
- SHA-256 + HMAC-SHA256 hash-chained immutable audit log with constant-time verifier.
- Per-tenant sliding-window circuit breaker (5 fails / 30s) and token-bucket rate limiter.
- Idempotency-Key deduplication, optimistic locking (409), cascading delete.
- CloudEvents 1.0 (`com.atelier.r30.sso_saml_oidc_scim_immutable_audit_log.v1`).
- <50ms SCIM-to-ReBAC propagation SLA evaluation.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlparse

from models.sql.r30_f27_sso_scim import (
    RjGammaEnterpriseAuditChainF27,
    RjGammaEnterpriseScimSyncF27,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

EVENT_TYPE = "com.atelier.r30.sso_saml_oidc_scim_immutable_audit_log.v1"
SCHEMA_VERSION = "internal.core.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/sso-saml-oidc-scim-immutable-audit-log"

SCIM_PROPAGATION_SLA_MS = 50.0
GENESIS_HASH = "0" * 64

IdpProtocol = Literal["SAML2", "OIDC"]
SyncStatus = Literal["ACTIVE", "PAUSED", "PROPAGATED", "DEGRADED"]

_GROUP_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")
_RELATION_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")
_MEMBER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._@:/-]{0,127}$")
_DISALLOWED_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1"})

F27_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F27_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)


class F27DomainError(Exception):
    """Structured domain error for R30-F27."""

    def __init__(
        self,
        http_status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.details = details or {}


class SsoScimCreateRequest(BaseModel):
    """Strict Pydantic v2 request payload for creating an SSO/SCIM sync configuration."""

    model_config = ConfigDict(extra="forbid")

    idp_protocol: IdpProtocol
    idp_issuer: str = Field(min_length=8, max_length=512)
    scim_group: str = Field(min_length=1, max_length=256)
    rebac_relation: str = Field(min_length=1, max_length=128)
    members: list[str] = Field(default_factory=list, max_length=500)
    saml_entity_id: str | None = Field(default=None, max_length=512)
    saml_cert_sha256: str | None = Field(default=None, max_length=128)
    oidc_client_id: str | None = Field(default=None, max_length=256)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SsoScimPatchRequest(BaseModel):
    """Strict Pydantic v2 request payload for optimistic-locked SSO/SCIM updates."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    idp_protocol: IdpProtocol | None = None
    idp_issuer: str | None = Field(default=None, min_length=8, max_length=512)
    scim_group: str | None = Field(default=None, min_length=1, max_length=256)
    rebac_relation: str | None = Field(default=None, min_length=1, max_length=128)
    status: Literal["ACTIVE", "PAUSED"] | None = None
    members: list[str] | None = Field(default=None, max_length=500)
    metadata: dict[str, Any] | None = None


class ScimPropagateRequest(BaseModel):
    """Strict Pydantic v2 request payload for atomic SCIM-to-ReBAC tuple propagation."""

    model_config = ConfigDict(extra="forbid")

    scim_group: str | None = Field(default=None, min_length=1, max_length=256)
    rebac_relation: str | None = Field(default=None, min_length=1, max_length=128)
    members: list[str] = Field(default_factory=list, max_length=500)
    reason: str = Field(default="scim_sync_propagation", min_length=1, max_length=256)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _compute_payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _get_f27_signing_secret() -> bytes:
    return get_validated_signing_secret(
        "RJ_GAMMA_SSO_SCIM_SIGNING_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )


def validate_idp_config(
    *,
    idp_protocol: IdpProtocol,
    idp_issuer: str,
    saml_entity_id: str | None = None,
    saml_cert_sha256: str | None = None,
    oidc_client_id: str | None = None,
) -> str:
    """Validate SAML 2.0 or OIDC issuer URL and protocol-specific attributes."""
    issuer = idp_issuer.strip()
    parsed = urlparse(issuer)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise F27DomainError(
            400,
            "R30_INVALID_IDP_ISSUER",
            "IdP issuer must be a valid HTTPS URL.",
            {"idp_issuer": issuer},
        )

    host = (parsed.hostname or "").strip().lower()
    if not host or host in _DISALLOWED_HOSTS:
        raise F27DomainError(
            400,
            "R30_INVALID_IDP_HOST",
            "IdP issuer host cannot be empty or loopback.",
            {"host": host},
        )
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            raise F27DomainError(
                400,
                "R30_INVALID_IDP_HOST",
                "IdP issuer host cannot resolve to a private or loopback IP.",
                {"host": host},
            )
    except ValueError:
        pass

    if idp_protocol == "SAML2":
        if saml_entity_id is not None and not saml_entity_id.strip():
            raise F27DomainError(
                400,
                "R30_INVALID_SAML_ENTITY_ID",
                "saml_entity_id cannot be blank when provided.",
            )
        if saml_cert_sha256 is not None:
            normalized_fp = saml_cert_sha256.strip().replace(":", "").lower()
            if not re.fullmatch(r"[0-9a-f]{64}", normalized_fp):
                raise F27DomainError(
                    400,
                    "R30_INVALID_SAML_CERT_FINGERPRINT",
                    "saml_cert_sha256 must be a valid 64-character hex SHA-256 fingerprint.",
                )
    elif idp_protocol == "OIDC":
        if oidc_client_id is not None and not oidc_client_id.strip():
            raise F27DomainError(
                400,
                "R30_INVALID_OIDC_CLIENT_ID",
                "oidc_client_id cannot be blank when provided.",
            )
    else:
        raise F27DomainError(
            400,
            "R30_UNSUPPORTED_IDP_PROTOCOL",
            f"Unsupported IdP protocol: {idp_protocol}",
        )

    return issuer


def map_scim_group_to_rebac_tuples(
    *,
    tenant_id: str,
    scim_group: str,
    rebac_relation: str,
    members: list[str] | None = None,
) -> list[dict[str, str]]:
    """Atomically map a SCIM 2.0 group and its members to ReBAC tuples (`group -> role:relation#member`)."""
    group = scim_group.strip()
    relation = rebac_relation.strip().lower()
    if not _GROUP_NAME_RE.fullmatch(group):
        raise F27DomainError(
            400,
            "R30_INVALID_SCIM_GROUP",
            "Invalid SCIM group identifier.",
            {"scim_group": scim_group},
        )
    if not _RELATION_RE.fullmatch(relation):
        raise F27DomainError(
            400,
            "R30_INVALID_REBAC_RELATION",
            "Invalid ReBAC relation name.",
            {"rebac_relation": rebac_relation},
        )

    mapping_expr = f"{group} -> role:{relation}#member"
    tuples: list[dict[str, str]] = [
        {
            "tenant_id": tenant_id,
            "object": f"role:{relation}",
            "relation": "member",
            "subject": f"group:{group}#member",
            "mapping": mapping_expr,
        }
    ]
    seen_members: set[str] = set()
    for raw_member in members or []:
        member = raw_member.strip()
        if not member:
            continue
        if not _MEMBER_ID_RE.fullmatch(member):
            raise F27DomainError(
                400,
                "R30_INVALID_SCIM_MEMBER",
                "Invalid SCIM member identifier.",
                {"member": member},
            )
        if member in seen_members:
            continue
        seen_members.add(member)
        tuples.append(
            {
                "tenant_id": tenant_id,
                "object": f"role:{relation}",
                "relation": "member",
                "subject": f"user:{member}",
                "mapping": f"{group}:{member} -> role:{relation}#member",
            }
        )
    return tuples


def evaluate_propagation_sla(propagation_latency_ms: float) -> bool:
    """Evaluate whether SCIM-to-ReBAC propagation latency satisfies the <50ms SLA."""
    return propagation_latency_ms < SCIM_PROPAGATION_SLA_MS


def compute_sync_audit_checksum(
    *,
    sync_id: str,
    tenant_id: str,
    status: str,
    version: int,
    idp_protocol: str,
    idp_issuer: str,
    scim_group: str,
    rebac_relation: str,
    tuples_json: str,
) -> str:
    """Compute HMAC-SHA256 tamper-evident checksum for a sync configuration row."""
    secret = _get_f27_signing_secret()
    material = _canonical_json(
        {
            "id": sync_id,
            "tenant_id": tenant_id,
            "status": status,
            "version": version,
            "idp_protocol": idp_protocol,
            "idp_issuer": idp_issuer,
            "scim_group": scim_group,
            "rebac_relation": rebac_relation,
            "tuples_json": tuples_json,
        }
    )
    return hmac.new(secret, material.encode("utf-8"), hashlib.sha256).hexdigest()


def compute_audit_entry_hash(
    *,
    sync_id: str,
    tenant_id: str,
    seq_no: int,
    action: str,
    actor_id: str,
    previous_hash: str,
    created_at: str,
) -> str:
    """Compute SHA-256 + HMAC-SHA256 chained hash for an immutable audit log entry."""
    secret = _get_f27_signing_secret()
    canonical = _canonical_json(
        {
            "sync_id": sync_id,
            "tenant_id": tenant_id,
            "seq_no": seq_no,
            "action": action,
            "actor_id": actor_id,
            "previous_hash": previous_hash,
            "created_at": created_at,
        }
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return hmac.new(secret, digest.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_audit_chain_entries(
    entries: list[RjGammaEnterpriseAuditChainF27],
) -> dict[str, Any]:
    """Verify full immutable hash chain integrity using constant-time HMAC comparisons."""
    expected_prev = GENESIS_HASH
    expected_seq = 1
    for entry in entries:
        if entry.seq_no != expected_seq:
            return {
                "valid": False,
                "entry_count": len(entries),
                "broken_at_seq": entry.seq_no,
                "reason": f"Expected seq_no {expected_seq}, got {entry.seq_no}.",
                "head_hash": expected_prev,
            }
        if not hmac.compare_digest(entry.previous_hash, expected_prev):
            return {
                "valid": False,
                "entry_count": len(entries),
                "broken_at_seq": entry.seq_no,
                "reason": "previous_hash mismatch detected.",
                "head_hash": expected_prev,
            }
        expected_entry_hash = compute_audit_entry_hash(
            sync_id=entry.sync_id,
            tenant_id=entry.tenant_id,
            seq_no=entry.seq_no,
            action=entry.action,
            actor_id=entry.actor_id,
            previous_hash=entry.previous_hash,
            created_at=entry.created_at,
        )
        if not hmac.compare_digest(entry.entry_hash, expected_entry_hash):
            return {
                "valid": False,
                "entry_count": len(entries),
                "broken_at_seq": entry.seq_no,
                "reason": "entry_hash HMAC verification failed.",
                "head_hash": expected_prev,
            }
        expected_prev = entry.entry_hash
        expected_seq += 1

    return {
        "valid": True,
        "entry_count": len(entries),
        "broken_at_seq": None,
        "reason": None,
        "head_hash": expected_prev,
    }


def _serialize_audit_entry(entry: RjGammaEnterpriseAuditChainF27) -> dict[str, Any]:
    return {
        "id": entry.id,
        "sync_id": entry.sync_id,
        "tenant_id": entry.tenant_id,
        "seq_no": entry.seq_no,
        "action": entry.action,
        "actor_id": entry.actor_id,
        "previous_hash": entry.previous_hash,
        "entry_hash": entry.entry_hash,
        "created_at": entry.created_at,
    }


def _serialize_sync(
    row: RjGammaEnterpriseScimSyncF27,
    *,
    propagation_latency_ms: float = 0.0,
    audit_entries: list[RjGammaEnterpriseAuditChainF27] | None = None,
) -> dict[str, Any]:
    expected_checksum = compute_sync_audit_checksum(
        sync_id=row.id,
        tenant_id=row.tenant_id,
        status=row.status,
        version=row.version,
        idp_protocol=row.idp_protocol,
        idp_issuer=row.idp_issuer,
        scim_group=row.scim_group,
        rebac_relation=row.rebac_relation,
        tuples_json=row.tuples_json,
    )
    checksum_valid = hmac.compare_digest(expected_checksum, row.audit_checksum)
    tuples_obj: list[dict[str, str]] = json.loads(row.tuples_json)
    latency_ms = round(propagation_latency_ms, 3)

    data: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "sync_id": row.id,
        "tenant_id": row.tenant_id,
        "status": row.status,
        "version": row.version,
        "idp_protocol": row.idp_protocol,
        "idp_issuer": row.idp_issuer,
        "scim_group": row.scim_group,
        "rebac_relation": row.rebac_relation,
        "rebac_tuples": tuples_obj,
        "tuple_count": len(tuples_obj),
        "payload_hash": row.payload_hash,
        "audit_checksum": row.audit_checksum,
        "checksum_valid": checksum_valid,
        "degraded_fallback_used": row.degraded_fallback_used,
        "propagation_latency_ms": latency_ms,
        "propagation_sla_budget_ms": SCIM_PROPAGATION_SLA_MS,
        "propagation_sla_ok": evaluate_propagation_sla(latency_ms),
        "audit_entries": [_serialize_audit_entry(e) for e in (audit_entries or [])],
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    cloudevent = build_cloudevent(
        event_type=EVENT_TYPE,
        source=EVENT_SOURCE,
        subject=row.id,
        tenant_id=row.tenant_id,
        data=data,
    )
    return {**data, "cloudevent": cloudevent}


class SsoScimAuditService:
    """Production service for R30-F27 SSO, SCIM-to-ReBAC mapping, and immutable audit chains."""

    async def _load_audit_entries(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        sync_id: str,
    ) -> list[RjGammaEnterpriseAuditChainF27]:
        return list(
            (
                await session.execute(
                    select(RjGammaEnterpriseAuditChainF27)
                    .where(
                        RjGammaEnterpriseAuditChainF27.tenant_id == tenant_id,
                        RjGammaEnterpriseAuditChainF27.sync_id == sync_id,
                    )
                    .order_by(RjGammaEnterpriseAuditChainF27.seq_no.asc())
                )
            )
            .scalars()
            .all()
        )

    async def _append_audit_entry(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        sync_id: str,
        action: str,
        actor_id: str,
        now_iso: str,
    ) -> RjGammaEnterpriseAuditChainF27:
        existing_entries = await self._load_audit_entries(
            session=session,
            tenant_id=tenant_id,
            sync_id=sync_id,
        )
        if existing_entries:
            last = existing_entries[-1]
            seq_no = last.seq_no + 1
            previous_hash = last.entry_hash
        else:
            seq_no = 1
            previous_hash = GENESIS_HASH

        entry_hash = compute_audit_entry_hash(
            sync_id=sync_id,
            tenant_id=tenant_id,
            seq_no=seq_no,
            action=action,
            actor_id=actor_id,
            previous_hash=previous_hash,
            created_at=now_iso,
        )
        entry = RjGammaEnterpriseAuditChainF27(
            id=f"aud_{uuid.uuid4().hex[:20]}",
            sync_id=sync_id,
            tenant_id=tenant_id,
            seq_no=seq_no,
            action=action,
            actor_id=actor_id,
            previous_hash=previous_hash,
            entry_hash=entry_hash,
            created_at=now_iso,
        )
        session.add(entry)
        return entry

    async def _get_row(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        sync_id: str,
    ) -> RjGammaEnterpriseScimSyncF27:
        row = (
            await session.execute(
                select(RjGammaEnterpriseScimSyncF27).where(
                    RjGammaEnterpriseScimSyncF27.id == sync_id,
                    RjGammaEnterpriseScimSyncF27.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F27DomainError(
                404,
                "R30_SYNC_NOT_FOUND",
                "SSO/SCIM sync record not found for this tenant.",
            )
        return row

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: SsoScimCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        if F27_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F27DomainError(
                503,
                "R30_CIRCUIT_OPEN",
                "SSO/SCIM circuit breaker is temporarily open for this tenant.",
            )

        try:
            issuer = validate_idp_config(
                idp_protocol=req.idp_protocol,
                idp_issuer=req.idp_issuer,
                saml_entity_id=req.saml_entity_id,
                saml_cert_sha256=req.saml_cert_sha256,
                oidc_client_id=req.oidc_client_id,
            )
            tuples = map_scim_group_to_rebac_tuples(
                tenant_id=tenant_id,
                scim_group=req.scim_group,
                rebac_relation=req.rebac_relation,
                members=req.members,
            )
        except F27DomainError:
            F27_CIRCUIT_BREAKER.record_failure(tenant_id)
            raise

        normalized_group = req.scim_group.strip()
        normalized_relation = req.rebac_relation.strip().lower()
        canonical_payload = {
            "idp_protocol": req.idp_protocol,
            "idp_issuer": issuer,
            "scim_group": normalized_group,
            "rebac_relation": normalized_relation,
            "members": sorted({m.strip() for m in req.members if m.strip()}),
            "saml_entity_id": req.saml_entity_id,
            "saml_cert_sha256": req.saml_cert_sha256,
            "oidc_client_id": req.oidc_client_id,
            "metadata": req.metadata,
        }
        payload_hash = _compute_payload_hash(canonical_payload)

        existing = (
            await session.execute(
                select(RjGammaEnterpriseScimSyncF27).where(
                    RjGammaEnterpriseScimSyncF27.tenant_id == tenant_id,
                    RjGammaEnterpriseScimSyncF27.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.payload_hash != payload_hash:
                raise F27DomainError(
                    409,
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key was already used with a different payload.",
                )
            audit_entries = await self._load_audit_entries(
                session=session,
                tenant_id=tenant_id,
                sync_id=existing.id,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return (
                _serialize_sync(
                    existing,
                    propagation_latency_ms=elapsed_ms,
                    audit_entries=audit_entries,
                ),
                False,
            )

        now_iso = _utc_now_iso()
        sync_id = f"sso_{uuid.uuid4().hex[:20]}"
        tuples_json = _canonical_json(tuples)
        audit_checksum = compute_sync_audit_checksum(
            sync_id=sync_id,
            tenant_id=tenant_id,
            status="ACTIVE",
            version=1,
            idp_protocol=req.idp_protocol,
            idp_issuer=issuer,
            scim_group=normalized_group,
            rebac_relation=normalized_relation,
            tuples_json=tuples_json,
        )

        row = RjGammaEnterpriseScimSyncF27(
            id=sync_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status="ACTIVE",
            version=1,
            idp_protocol=req.idp_protocol,
            idp_issuer=issuer,
            scim_group=normalized_group,
            rebac_relation=normalized_relation,
            tuples_json=tuples_json,
            payload_hash=payload_hash,
            audit_checksum=audit_checksum,
            degraded_fallback_used=False,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(row)
        entry = await self._append_audit_entry(
            session=session,
            tenant_id=tenant_id,
            sync_id=sync_id,
            action="SSO_SCIM_CONFIG_CREATED",
            actor_id=actor_id,
            now_iso=now_iso,
        )
        await session.commit()
        await session.refresh(row)
        await session.refresh(entry)
        F27_CIRCUIT_BREAKER.record_success(tenant_id)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return (
            _serialize_sync(
                row,
                propagation_latency_ms=elapsed_ms,
                audit_entries=[entry],
            ),
            True,
        )

    async def list_syncs(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        started = time.perf_counter()
        rows = (
            (
                await session.execute(
                    select(RjGammaEnterpriseScimSyncF27)
                    .where(RjGammaEnterpriseScimSyncF27.tenant_id == tenant_id)
                    .order_by(RjGammaEnterpriseScimSyncF27.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return [_serialize_sync(row, propagation_latency_ms=elapsed_ms) for row in rows]

    async def get_sync(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        sync_id: str,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_row(session=session, tenant_id=tenant_id, sync_id=sync_id)
        audit_entries = await self._load_audit_entries(
            session=session,
            tenant_id=tenant_id,
            sync_id=row.id,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_sync(
            row,
            propagation_latency_ms=elapsed_ms,
            audit_entries=audit_entries,
        )

    async def patch_sync(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        sync_id: str,
        req: SsoScimPatchRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_row(session=session, tenant_id=tenant_id, sync_id=sync_id)
        if row.version != req.expected_version:
            raise F27DomainError(
                409,
                "R30_OPTIMISTIC_LOCK_CONFLICT",
                "SSO/SCIM sync version mismatch; reload and retry.",
                {"expected_version": req.expected_version, "current_version": row.version},
            )

        if req.idp_protocol is not None:
            row.idp_protocol = req.idp_protocol
        if req.idp_issuer is not None:
            row.idp_issuer = validate_idp_config(
                idp_protocol="SAML2" if row.idp_protocol == "SAML2" else "OIDC",
                idp_issuer=req.idp_issuer,
            )
        if req.scim_group is not None:
            row.scim_group = req.scim_group.strip()
        if req.rebac_relation is not None:
            row.rebac_relation = req.rebac_relation.strip().lower()
        if req.status is not None:
            row.status = req.status
        if req.members is not None or req.scim_group is not None or req.rebac_relation is not None:
            existing_tuples = json.loads(row.tuples_json)
            existing_members = [
                t["subject"].split(":", 1)[1]
                for t in existing_tuples
                if t.get("subject", "").startswith("user:")
            ]
            new_tuples = map_scim_group_to_rebac_tuples(
                tenant_id=tenant_id,
                scim_group=row.scim_group,
                rebac_relation=row.rebac_relation,
                members=req.members if req.members is not None else existing_members,
            )
            row.tuples_json = _canonical_json(new_tuples)

        now_iso = _utc_now_iso()
        row.version += 1
        row.updated_at = now_iso
        row.audit_checksum = compute_sync_audit_checksum(
            sync_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            idp_protocol=row.idp_protocol,
            idp_issuer=row.idp_issuer,
            scim_group=row.scim_group,
            rebac_relation=row.rebac_relation,
            tuples_json=row.tuples_json,
        )
        session.add(row)
        await self._append_audit_entry(
            session=session,
            tenant_id=tenant_id,
            sync_id=row.id,
            action="SSO_SCIM_CONFIG_UPDATED",
            actor_id=actor_id,
            now_iso=now_iso,
        )
        await session.commit()
        await session.refresh(row)

        audit_entries = await self._load_audit_entries(
            session=session,
            tenant_id=tenant_id,
            sync_id=row.id,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return _serialize_sync(
            row,
            propagation_latency_ms=elapsed_ms,
            audit_entries=audit_entries,
        )

    async def propagate_scim(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        sync_id: str,
        req: ScimPropagateRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        if F27_CIRCUIT_BREAKER.is_open(tenant_id):
            raise F27DomainError(
                503,
                "R30_CIRCUIT_OPEN",
                "SSO/SCIM circuit breaker is temporarily open for this tenant.",
            )

        row = await self._get_row(session=session, tenant_id=tenant_id, sync_id=sync_id)
        target_group = (req.scim_group or row.scim_group).strip()
        target_relation = (req.rebac_relation or row.rebac_relation).strip().lower()
        existing_tuples = json.loads(row.tuples_json)
        existing_members = [
            t["subject"].split(":", 1)[1]
            for t in existing_tuples
            if t.get("subject", "").startswith("user:")
        ]
        members_to_map = req.members if req.members else existing_members
        try:
            mapped_tuples = map_scim_group_to_rebac_tuples(
                tenant_id=tenant_id,
                scim_group=target_group,
                rebac_relation=target_relation,
                members=members_to_map,
            )
        except F27DomainError:
            F27_CIRCUIT_BREAKER.record_failure(tenant_id)
            raise

        now_iso = _utc_now_iso()
        row.scim_group = target_group
        row.rebac_relation = target_relation
        row.tuples_json = _canonical_json(mapped_tuples)
        row.status = "PROPAGATED"
        row.version += 1
        row.updated_at = now_iso
        row.audit_checksum = compute_sync_audit_checksum(
            sync_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            idp_protocol=row.idp_protocol,
            idp_issuer=row.idp_issuer,
            scim_group=row.scim_group,
            rebac_relation=row.rebac_relation,
            tuples_json=row.tuples_json,
        )
        session.add(row)
        entry = await self._append_audit_entry(
            session=session,
            tenant_id=tenant_id,
            sync_id=row.id,
            action="SCIM_REBAC_PROPAGATED",
            actor_id=actor_id,
            now_iso=now_iso,
        )
        await session.commit()
        await session.refresh(row)
        await session.refresh(entry)
        F27_CIRCUIT_BREAKER.record_success(tenant_id)

        audit_entries = await self._load_audit_entries(
            session=session,
            tenant_id=tenant_id,
            sync_id=row.id,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        serialized = _serialize_sync(
            row,
            propagation_latency_ms=elapsed_ms,
            audit_entries=audit_entries,
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "sync_id": row.id,
            "tenant_id": tenant_id,
            "status": row.status,
            "version": row.version,
            "reason": req.reason,
            "rebac_tuples": mapped_tuples,
            "tuple_count": len(mapped_tuples),
            "propagation_latency_ms": elapsed_ms,
            "propagation_sla_budget_ms": SCIM_PROPAGATION_SLA_MS,
            "propagation_sla_ok": evaluate_propagation_sla(elapsed_ms),
            "audit_entry": _serialize_audit_entry(entry),
            "sync": serialized,
            "cloudevent": serialized["cloudevent"],
        }

    async def verify_audit(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        sync_id: str,
    ) -> dict[str, Any]:
        row = await self._get_row(session=session, tenant_id=tenant_id, sync_id=sync_id)
        entries = await self._load_audit_entries(
            session=session,
            tenant_id=tenant_id,
            sync_id=row.id,
        )
        result = verify_audit_chain_entries(entries)
        expected_checksum = compute_sync_audit_checksum(
            sync_id=row.id,
            tenant_id=row.tenant_id,
            status=row.status,
            version=row.version,
            idp_protocol=row.idp_protocol,
            idp_issuer=row.idp_issuer,
            scim_group=row.scim_group,
            rebac_relation=row.rebac_relation,
            tuples_json=row.tuples_json,
        )
        checksum_valid = hmac.compare_digest(expected_checksum, row.audit_checksum)
        return {
            "schema_version": SCHEMA_VERSION,
            "sync_id": row.id,
            "tenant_id": tenant_id,
            "chain_valid": result["valid"] and checksum_valid,
            "checksum_valid": checksum_valid,
            "entry_count": result["entry_count"],
            "broken_at_seq": result["broken_at_seq"],
            "reason": result["reason"],
            "head_hash": result["head_hash"],
            "entries": [_serialize_audit_entry(e) for e in entries],
        }

    async def delete_sync(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        sync_id: str,
    ) -> dict[str, Any]:
        row = await self._get_row(session=session, tenant_id=tenant_id, sync_id=sync_id)
        audit_del_result = await session.execute(
            delete(RjGammaEnterpriseAuditChainF27).where(
                RjGammaEnterpriseAuditChainF27.sync_id == sync_id,
                RjGammaEnterpriseAuditChainF27.tenant_id == tenant_id,
            )
        )
        deleted_audit_count = int(audit_del_result.rowcount or 0)
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "sync_id": sync_id,
            "status": "DELETED",
            "cascaded_audit_entries_deleted": deleted_audit_count,
        }
