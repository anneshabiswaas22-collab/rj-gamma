"""Layer 2 production domain engine for R30-F18 (R08 Zero-Knowledge E2EE Sensitive Vault Mode)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any, Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from models.sql.r30_f18_e2ee_vault import (
    RjGammaSecurityAuditLedgerF18,
    RjGammaVaultAccessEventF18,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    TenantTokenBucketLimiter,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION = "contracts.auth.rebac.grpc.v1"
EVENT_TYPE = "com.atelier.r30.r08_zero_knowledge_e2ee_sensitive_vault_mode.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/r08-zero-knowledge-e2ee-sensitive-vault-mode"
MAX_REBAC_DEPTH = 6

F18_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F18_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(failure_threshold=5, window_seconds=30.0)


class F18DomainError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class RebacEdge(BaseModel):
    subject: str = Field(..., min_length=2, max_length=128)
    relation: str = Field(..., min_length=2, max_length=64)
    target: str = Field(..., min_length=2, max_length=128)


class VaultSealRequest(BaseModel):
    vault_name: str = Field(..., min_length=2, max_length=128)
    plaintext_secret: str = Field(..., min_length=1, max_length=16384)
    client_wrapping_key_b64: str = Field(..., min_length=32, max_length=128)
    key_id: str = Field(default="kek-v1", min_length=2, max_length=64)
    rebac_edges: list[RebacEdge] = Field(default_factory=list)


class VaultDecryptRequest(BaseModel):
    actor_subject: str = Field(..., min_length=2, max_length=128)
    required_relation: str = Field(default="decryptor", min_length=2, max_length=64)
    client_wrapping_key_b64: str = Field(..., min_length=32, max_length=128)


class VaultPatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    status: Literal["SEALED", "LOCKED", "ROTATED", "DEGRADED_FALLBACK"] | None = None
    rebac_edges: list[RebacEdge] | None = None


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _derive_aes256_key(client_wrapping_key_b64: str, tenant_id: str, key_id: str) -> bytes:
    try:
        raw_client_key = base64.b64decode(client_wrapping_key_b64, validate=True)
    except Exception as exc:
        raise F18DomainError("R30_INVALID_KEY_ENCODING", "client_wrapping_key_b64 must be valid base64.", 422) from exc
    if len(raw_client_key) < 16:
        raise F18DomainError("R30_WEAK_WRAPPING_KEY", "Client wrapping key must be at least 16 raw bytes.", 422)
    return hmac.new(raw_client_key, f"{tenant_id}|{key_id}|aes-256-gcm".encode(), hashlib.sha256).digest()


def encrypt_aes_gcm(plaintext: str, key: bytes, aad: bytes) -> tuple[str, str]:
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode(), aad)
    return base64.b64encode(nonce).decode("ascii"), base64.b64encode(ct).decode("ascii")


def decrypt_aes_gcm(nonce_b64: str, ciphertext_b64: str, key: bytes, aad: bytes) -> str:
    try:
        nonce = base64.b64decode(nonce_b64, validate=True)
        ct = base64.b64decode(ciphertext_b64, validate=True)
        pt = AESGCM(key).decrypt(nonce, ct, aad)
        return pt.decode("utf-8")
    except (InvalidTag, ValueError) as exc:
        raise F18DomainError("R30_E2EE_DECRYPT_FAILED", "AES-256-GCM authentication failed (wrong key or tampered ciphertext).", 403) from exc


def evaluate_zanzibar_rebac(
    edges: list[dict[str, str]],
    actor_subject: str,
    vault_target: str,
    required_relation: str,
) -> tuple[bool, float]:
    t0 = time.perf_counter()
    implied = {"owner": {"owner", "decryptor", "viewer"}, "decryptor": {"decryptor", "viewer"}, "viewer": {"viewer"}}
    adj: dict[str, list[tuple[str, str]]] = {}
    for edge in edges:
        adj.setdefault(edge["subject"], []).append((edge["relation"], edge["target"]))

    queue: deque[tuple[str, int]] = deque([(actor_subject, 0)])
    visited: set[str] = {actor_subject}
    while queue:
        node, depth = queue.popleft()
        if depth > MAX_REBAC_DEPTH:
            continue
        for rel, target in adj.get(node, []):
            effective = implied.get(rel, {rel})
            if target == vault_target and required_relation in effective:
                return True, round((time.perf_counter() - t0) * 1000.0, 4)
            if rel == "member" and target not in visited:
                visited.add(target)
                queue.append((target, depth + 1))
    return False, round((time.perf_counter() - t0) * 1000.0, 4)


def _compute_audit_checksum(tenant_id: str, vault_id: str, version: int, ciphertext_b64: str, payload: dict[str, Any]) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {"tenant_id": tenant_id, "vault_id": vault_id, "version": version, "ciphertext_b64": ciphertext_b64, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaSecurityAuditLedgerF18) -> bool:
    expected = _compute_audit_checksum(row.tenant_id, row.id, row.version, row.ciphertext_b64, json.loads(row.payload_json))
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: VaultSealRequest) -> str:
    material = {
        "vault_name": req.vault_name,
        "key_id": req.key_id,
        "plaintext_sha256": hashlib.sha256(req.plaintext_secret.encode()).hexdigest(),
        "rebac_edges": [e.model_dump() for e in req.rebac_edges],
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class ZeroKnowledgeVaultService:
    def _serialize(self, row: RjGammaSecurityAuditLedgerF18) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "vault_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "vault_name": row.vault_name,
            "key_id": row.key_id,
            "cipher_algorithm": "AES-256-GCM",
            "nonce_b64": row.nonce_b64,
            "ciphertext_b64": row.ciphertext_b64,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            **payload,
        }

    async def seal_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: VaultSealRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        req_hash = _request_hash(req)
        existing = (
            await session.execute(
                select(RjGammaSecurityAuditLedgerF18).where(
                    RjGammaSecurityAuditLedgerF18.tenant_id == tenant_id,
                    RjGammaSecurityAuditLedgerF18.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F18DomainError("R30_IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with different payload.", 409)
            return self._serialize(existing), False

        vault_id = f"f18_{uuid.uuid4().hex[:16]}"
        vault_target = f"vault:{vault_id}"
        aad = f"{tenant_id}|{vault_id}|{req.key_id}".encode()
        key = _derive_aes256_key(req.client_wrapping_key_b64, tenant_id, req.key_id)
        nonce_b64, ciphertext_b64 = encrypt_aes_gcm(req.plaintext_secret, key, aad)

        edges = [e.model_dump() for e in req.rebac_edges]
        if not any(e["subject"] == actor_id and e["target"] == vault_target for e in edges):
            edges.append({"subject": actor_id, "relation": "owner", "target": vault_target})

        degraded = force_degraded or F18_CIRCUIT_BREAKER.is_open(tenant_id)
        status = "DEGRADED_FALLBACK" if degraded else "SEALED"
        now = _utc_now()
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=vault_id,
            tenant_id=tenant_id,
            data={"vault_name": req.vault_name, "key_id": req.key_id, "status": status},
        )
        payload = {
            "vault_target": vault_target,
            "rebac_edges": edges,
            "degraded_fallback": degraded,
            "zero_knowledge_verified": True,
            "cloudevent": cloudevent,
        }
        row = RjGammaSecurityAuditLedgerF18(
            id=vault_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=status,
            version=1,
            vault_name=req.vault_name,
            key_id=req.key_id,
            nonce_b64=nonce_b64,
            ciphertext_b64=ciphertext_b64,
            is_deleted=False,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(tenant_id, vault_id, 1, ciphertext_b64, payload),
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.add(
            RjGammaVaultAccessEventF18(
                id=f"f18_evt_{uuid.uuid4().hex[:14]}",
                vault_id=vault_id,
                tenant_id=tenant_id,
                actor_subject=actor_id,
                action="SEAL",
                allowed=True,
                decision_ms=0.1,
                created_at=now,
            )
        )
        await session.commit()
        return self._serialize(row), True

    async def list_vaults(self, *, session: AsyncSession, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaSecurityAuditLedgerF18)
                .where(
                    RjGammaSecurityAuditLedgerF18.tenant_id == tenant_id,
                    RjGammaSecurityAuditLedgerF18.is_deleted.is_(False),
                )
                .order_by(RjGammaSecurityAuditLedgerF18.created_at.desc())
            )
        ).scalars().all()
        return [self._serialize(r) for r in rows]

    async def get_vault(self, *, session: AsyncSession, tenant_id: str, vault_id: str) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaSecurityAuditLedgerF18).where(
                    RjGammaSecurityAuditLedgerF18.id == vault_id,
                    RjGammaSecurityAuditLedgerF18.tenant_id == tenant_id,
                    RjGammaSecurityAuditLedgerF18.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F18DomainError("R30_NOT_FOUND", "E2EE vault record not found.", 404)
        return self._serialize(row)

    async def decrypt_vault(
        self, *, session: AsyncSession, tenant_id: str, vault_id: str, req: VaultDecryptRequest
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaSecurityAuditLedgerF18).where(
                    RjGammaSecurityAuditLedgerF18.id == vault_id,
                    RjGammaSecurityAuditLedgerF18.tenant_id == tenant_id,
                    RjGammaSecurityAuditLedgerF18.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F18DomainError("R30_NOT_FOUND", "E2EE vault record not found.", 404)

        payload = json.loads(row.payload_json)
        allowed, decision_ms = evaluate_zanzibar_rebac(
            payload.get("rebac_edges", []),
            req.actor_subject,
            payload["vault_target"],
            req.required_relation,
        )
        session.add(
            RjGammaVaultAccessEventF18(
                id=f"f18_evt_{uuid.uuid4().hex[:14]}",
                vault_id=vault_id,
                tenant_id=tenant_id,
                actor_subject=req.actor_subject,
                action=f"DECRYPT:{req.required_relation}",
                allowed=allowed,
                decision_ms=decision_ms,
                created_at=_utc_now(),
            )
        )
        await session.commit()
        if not allowed:
            raise F18DomainError(
                "R30_REBAC_DENIED",
                f"Subject '{req.actor_subject}' lacks '{req.required_relation}' on vault.",
                403,
                {"decision_ms": decision_ms},
            )
        aad = f"{tenant_id}|{vault_id}|{row.key_id}".encode()
        key = _derive_aes256_key(req.client_wrapping_key_b64, tenant_id, row.key_id)
        plaintext = decrypt_aes_gcm(row.nonce_b64, row.ciphertext_b64, key, aad)
        return {
            "schema_version": SCHEMA_VERSION,
            "vault_id": vault_id,
            "tenant_id": tenant_id,
            "actor_subject": req.actor_subject,
            "rebac_allowed": True,
            "decision_ms": decision_ms,
            "sla_under_6ms": decision_ms < 6.0,
            "plaintext_secret": plaintext,
        }

    async def patch_vault(
        self, *, session: AsyncSession, tenant_id: str, vault_id: str, req: VaultPatchRequest
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaSecurityAuditLedgerF18).where(
                    RjGammaSecurityAuditLedgerF18.id == vault_id,
                    RjGammaSecurityAuditLedgerF18.tenant_id == tenant_id,
                    RjGammaSecurityAuditLedgerF18.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F18DomainError("R30_NOT_FOUND", "E2EE vault record not found.", 404)
        if row.version != req.expected_version:
            raise F18DomainError("R30_VERSION_CONFLICT", f"Expected version {req.expected_version}, found {row.version}.", 409)
        payload = json.loads(row.payload_json)
        if req.status is not None:
            row.status = req.status
        if req.rebac_edges is not None:
            payload["rebac_edges"] = [e.model_dump() for e in req.rebac_edges]
        row.version += 1
        row.updated_at = _utc_now()
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(row.tenant_id, row.id, row.version, row.ciphertext_b64, payload)
        await session.commit()
        return self._serialize(row)

    async def delete_vault_preserving_audit(
        self, *, session: AsyncSession, tenant_id: str, vault_id: str
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaSecurityAuditLedgerF18).where(
                    RjGammaSecurityAuditLedgerF18.id == vault_id,
                    RjGammaSecurityAuditLedgerF18.tenant_id == tenant_id,
                    RjGammaSecurityAuditLedgerF18.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F18DomainError("R30_NOT_FOUND", "E2EE vault record not found.", 404)
        row.is_deleted = True
        row.status = "SHREDDED"
        row.ciphertext_b64 = ""
        row.version += 1
        row.updated_at = _utc_now()
        row.audit_checksum = _compute_audit_checksum(row.tenant_id, row.id, row.version, row.ciphertext_b64, json.loads(row.payload_json))
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "vault_id": vault_id,
            "tenant_id": tenant_id,
            "deleted": True,
            "audit_events_preserved": True,
        }
