"""Core production service for R30-F68 (Zero-Retention E2EE Board & M&A Vault R08)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from models.sql.r30_f68_e2ee_board_vault import (
    E2eeBoardVaultF68,
    E2eeMlsEnvelopeF68,
)
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

EVENT_TYPE = "com.atelier.r30.zero_retention_e2ee_board_ma_vault.v1"
EVENT_SOURCE = "urn:atelier:rj-gamma:r30-f68"
DEV_FALLBACK_SECRET = "dev-only-rj-gamma-f68-signing-secret"

CipherSuite = Literal["AES-256-GCM", "MLS_128_DHKEMX25519_AES128GCM_SHA256"]
VaultStatus = Literal["sealed", "rotated", "archived"]

_NONCE_HEX_RE = re.compile(r"^[0-9a-fA-F]{24}$")
_AUTH_TAG_HEX_RE = re.compile(r"^[0-9a-fA-F]{32}$")


def _signing_secret() -> bytes:
    secret = os.getenv("RJ_GAMMA_F68_SECRET") or os.getenv("RJ_GAMMA_SIGNING_SECRET")
    if not secret:
        if os.getenv("RJ_GAMMA_ENV", "development").lower() == "production":
            raise HTTPException(
                status_code=500, detail="Missing production signing secret for R30-F68"
            )
        secret = DEV_FALLBACK_SECRET
    return secret.encode()


def compute_hmac_checksum(
    tenant_id: str, idempotency_key: str, status: str, payload_hash: str
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{payload_hash}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    tenant_id: str, idempotency_key: str, status: str, payload_hash: str, expected: str
) -> bool:
    computed = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
    return hmac.compare_digest(computed, expected)


def validate_e2ee_envelope(
    *,
    nonce_hex: str,
    auth_tag_hex: str,
    ciphertext_b64: str,
    zdr_enforced: bool,
) -> bytes:
    """Strictly validate E2EE AES-GCM/MLS envelope fields (raises HTTP 400 on failure)."""
    if zdr_enforced is not True:
        raise HTTPException(
            status_code=400,
            detail="Zero-data-retention (zdr_enforced=true) is mandatory for E2EE vaults",
        )
    if not _NONCE_HEX_RE.fullmatch((nonce_hex or "").strip()):
        raise HTTPException(
            status_code=400,
            detail="Invalid nonce_hex: expected exactly 24 hex characters (96-bit nonce)",
        )
    if not _AUTH_TAG_HEX_RE.fullmatch((auth_tag_hex or "").strip()):
        raise HTTPException(
            status_code=400,
            detail="Invalid auth_tag_hex: expected exactly 32 hex characters (128-bit GCM tag)",
        )
    cleaned_ct = (ciphertext_b64 or "").strip()
    if not cleaned_ct:
        raise HTTPException(
            status_code=400,
            detail="Invalid ciphertext_b64: non-empty base64 ciphertext is required",
        )
    try:
        raw_ct = base64.b64decode(cleaned_ct.encode(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail="Invalid ciphertext_b64: malformed base64 encoding",
        ) from exc
    if not raw_ct:
        raise HTTPException(
            status_code=400,
            detail="Invalid ciphertext_b64: decoded ciphertext cannot be empty",
        )
    return raw_ct


def compute_envelope_sha256(
    nonce_hex: str, auth_tag_hex: str, ciphertext_b64: str
) -> str:
    canonical = f"{nonce_hex.lower()}|{auth_tag_hex.lower()}|{ciphertext_b64}".encode()
    return hashlib.sha256(canonical).hexdigest()


class SlidingWindowCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (5 failures within 30 seconds)."""

    def __init__(self, max_failures: int = 5, window_seconds: float = 30.0) -> None:
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        q = self._failures[tenant_id]
        while q and (now - q[0]) > self.window_seconds:
            q.popleft()
        return q

    def check(self, tenant_id: str) -> None:
        if len(self._prune(tenant_id, time.monotonic())) >= self.max_failures:
            raise HTTPException(
                status_code=503, detail="R30-F68 circuit breaker open for tenant"
            )

    def record_failure(self, tenant_id: str) -> None:
        now = time.monotonic()
        q = self._prune(tenant_id, now)
        q.append(now)

    def record_success(self, tenant_id: str) -> None:
        self._failures[tenant_id].clear()


class AdaptiveTokenBucketLimiter:
    """Per-tenant adaptive token-bucket rate limiter."""

    def __init__(self, capacity: float = 30.0, refill_per_sec: float = 15.0) -> None:
        self.capacity = capacity
        self.refill_per_sec = refill_per_sec
        self._state: dict[str, tuple[float, float]] = {}

    def consume(self, tenant_id: str, cost: float = 1.0) -> None:
        now = time.monotonic()
        tokens, last = self._state.get(tenant_id, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.refill_per_sec)
        if tokens < cost:
            self._state[tenant_id] = (tokens, now)
            raise HTTPException(status_code=429, detail="R30-F68 rate limit exceeded")
        self._state[tenant_id] = (tokens - cost, now)


BREAKER = SlidingWindowCircuitBreaker()
LIMITER = AdaptiveTokenBucketLimiter()


def validate_dag_acyclic(nodes: list[str], edges: list[tuple[str, str]]) -> None:
    """Kahn's topological sort cycle validation (raises HTTP 400 on cycles)."""
    in_degree: dict[str, int] = {n: 0 for n in nodes}
    adj: dict[str, list[str]] = defaultdict(list)
    for src, dst in edges:
        if src not in in_degree:
            in_degree[src] = 0
        if dst not in in_degree:
            in_degree[dst] = 0
        adj[src].append(dst)
        in_degree[dst] += 1
    queue = deque([n for n, d in in_degree.items() if d == 0])
    visited = 0
    while queue:
        u = queue.popleft()
        visited += 1
        for v in adj[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                queue.append(v)
    if visited != len(in_degree):
        raise HTTPException(
            status_code=400, detail="Cyclic MLS key-ratchet dependency DAG detected"
        )


def build_cloudevent(subject: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": f"ce-{uuid.uuid4().hex}",
        "source": EVENT_SOURCE,
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


class CreateE2eeVaultRequest(BaseModel):
    deck_id: str = Field(min_length=1, max_length=64)
    vault_name: str = Field(min_length=1, max_length=200)
    mls_group_id: str = Field(min_length=1, max_length=128)
    mls_epoch: int = Field(default=1, ge=1)
    cipher_suite: CipherSuite = "AES-256-GCM"
    zdr_enforced: bool = True
    nonce_hex: str = ""
    auth_tag_hex: str = ""
    ciphertext_b64: str = ""
    dependency_nodes: list[str] = Field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = Field(default_factory=list)


class UpdateE2eeVaultRequest(BaseModel):
    expected_version: int = Field(ge=1)
    vault_name: str | None = Field(default=None, min_length=1, max_length=200)
    mls_epoch: int | None = Field(default=None, ge=1)
    cipher_suite: CipherSuite | None = None
    zdr_enforced: bool | None = None
    status: VaultStatus | None = None
    nonce_hex: str | None = None
    auth_tag_hex: str | None = None
    ciphertext_b64: str | None = None


class E2eeBoardVaultService:
    """Async SQLModel service for R30-F68 Zero-Retention E2EE Board & M&A Vault."""

    @staticmethod
    def _serialize(
        row: E2eeBoardVaultF68,
        envelopes: list[E2eeMlsEnvelopeF68] | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "deck_id": row.deck_id,
            "vault_name": row.vault_name,
            "mls_group_id": row.mls_group_id,
            "mls_epoch": row.mls_epoch,
            "cipher_suite": row.cipher_suite,
            "zdr_enforced": row.zdr_enforced,
            "ciphertext_sha256": row.ciphertext_sha256,
            "status": row.status,
            "version": row.version,
            "payload_hash": row.payload_hash,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_hmac_checksum(
                row.tenant_id,
                row.idempotency_key,
                row.status,
                row.payload_hash,
                row.audit_checksum,
            ),
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        if envelopes is not None:
            payload["envelopes"] = [
                {
                    "id": env.id,
                    "epoch": env.epoch,
                    "nonce_hex": env.nonce_hex,
                    "auth_tag_hex": env.auth_tag_hex,
                    "ciphertext_b64": env.ciphertext_b64,
                    "envelope_sha256": env.envelope_sha256,
                    "created_at": env.created_at,
                }
                for env in envelopes
            ]
        if event is not None:
            payload["cloudevent"] = event
        return payload

    @classmethod
    async def create(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        actor_id: str,
        idempotency_key: str,
        req: CreateE2eeVaultRequest,
    ) -> tuple[dict[str, Any], bool]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        raw_ct = validate_e2ee_envelope(
            nonce_hex=req.nonce_hex,
            auth_tag_hex=req.auth_tag_hex,
            ciphertext_b64=req.ciphertext_b64,
            zdr_enforced=req.zdr_enforced,
        )
        if req.dependency_nodes or req.dependency_edges:
            validate_dag_acyclic(req.dependency_nodes, req.dependency_edges)

        existing = (
            await session.execute(
                select(E2eeBoardVaultF68).where(
                    E2eeBoardVaultF68.tenant_id == tenant_id,
                    E2eeBoardVaultF68.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            envelopes = list(
                (
                    await session.execute(
                        select(E2eeMlsEnvelopeF68)
                        .where(
                            E2eeMlsEnvelopeF68.tenant_id == tenant_id,
                            E2eeMlsEnvelopeF68.vault_id == existing.id,
                        )
                        .order_by(E2eeMlsEnvelopeF68.epoch.asc())
                    )
                )
                .scalars()
                .all()
            )
            return cls._serialize(existing, envelopes=envelopes), False

        nonce_clean = req.nonce_hex.strip().lower()
        tag_clean = req.auth_tag_hex.strip().lower()
        ct_clean = req.ciphertext_b64.strip()
        ct_sha256 = hashlib.sha256(raw_ct).hexdigest()
        env_sha256 = compute_envelope_sha256(nonce_clean, tag_clean, ct_clean)

        canonical = json.dumps(
            {
                "deck_id": req.deck_id,
                "vault_name": req.vault_name,
                "mls_group_id": req.mls_group_id,
                "mls_epoch": req.mls_epoch,
                "cipher_suite": req.cipher_suite,
                "zdr_enforced": req.zdr_enforced,
                "ciphertext_sha256": ct_sha256,
            },
            sort_keys=True,
        )
        payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        status = "sealed"
        checksum = compute_hmac_checksum(tenant_id, idempotency_key, status, payload_hash)
        now_iso = datetime.now(UTC).isoformat()
        vault_id = f"vlt-{uuid.uuid4().hex[:12]}"

        row = E2eeBoardVaultF68(
            id=vault_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            deck_id=req.deck_id,
            vault_name=req.vault_name,
            mls_group_id=req.mls_group_id,
            mls_epoch=req.mls_epoch,
            cipher_suite=req.cipher_suite,
            zdr_enforced=req.zdr_enforced,
            ciphertext_sha256=ct_sha256,
            status=status,
            version=1,
            payload_hash=payload_hash,
            audit_checksum=checksum,
            created_by=actor_id,
            created_at=now_iso,
            updated_at=now_iso,
        )
        env_row = E2eeMlsEnvelopeF68(
            id=f"env-{uuid.uuid4().hex[:12]}",
            vault_id=vault_id,
            tenant_id=tenant_id,
            epoch=req.mls_epoch,
            nonce_hex=nonce_clean,
            auth_tag_hex=tag_clean,
            ciphertext_b64=ct_clean,
            envelope_sha256=env_sha256,
            created_at=now_iso,
        )
        session.add(row)
        session.add(env_row)
        await session.commit()
        await session.refresh(row)
        BREAKER.record_success(tenant_id)
        event = build_cloudevent(
            subject=vault_id,
            data={
                "tenant_id": tenant_id,
                "mls_group_id": row.mls_group_id,
                "mls_epoch": row.mls_epoch,
                "cipher_suite": row.cipher_suite,
                "zdr_enforced": row.zdr_enforced,
                "ciphertext_sha256": ct_sha256,
            },
        )
        return cls._serialize(row, envelopes=[env_row], event=event), True

    @classmethod
    async def list_items(
        cls, session: AsyncSession, *, tenant_id: str
    ) -> list[dict[str, Any]]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        rows = list(
            (
                await session.execute(
                    select(E2eeBoardVaultF68)
                    .where(E2eeBoardVaultF68.tenant_id == tenant_id)
                    .order_by(E2eeBoardVaultF68.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [cls._serialize(r) for r in rows]

    @classmethod
    async def get_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(E2eeBoardVaultF68).where(
                    E2eeBoardVaultF68.tenant_id == tenant_id,
                    E2eeBoardVaultF68.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="E2EE board vault not found")
        envelopes = list(
            (
                await session.execute(
                    select(E2eeMlsEnvelopeF68)
                    .where(
                        E2eeMlsEnvelopeF68.tenant_id == tenant_id,
                        E2eeMlsEnvelopeF68.vault_id == row.id,
                    )
                    .order_by(E2eeMlsEnvelopeF68.epoch.asc())
                )
            )
            .scalars()
            .all()
        )
        return cls._serialize(row, envelopes=envelopes)

    @classmethod
    async def update_item(
        cls,
        session: AsyncSession,
        *,
        tenant_id: str,
        item_id: str,
        req: UpdateE2eeVaultRequest,
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        if req.zdr_enforced is False:
            raise HTTPException(
                status_code=400,
                detail="Zero-data-retention (zdr_enforced=true) cannot be disabled",
            )
        row = (
            await session.execute(
                select(E2eeBoardVaultF68).where(
                    E2eeBoardVaultF68.tenant_id == tenant_id,
                    E2eeBoardVaultF68.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="E2EE board vault not found")
        if row.version != req.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"Optimistic lock version conflict: expected {req.expected_version}, actual {row.version}",
            )

        if req.vault_name is not None:
            row.vault_name = req.vault_name
        if req.mls_epoch is not None:
            row.mls_epoch = req.mls_epoch
        if req.cipher_suite is not None:
            row.cipher_suite = req.cipher_suite
        if req.status is not None:
            row.status = req.status

        now_iso = datetime.now(UTC).isoformat()
        env_fields = (req.nonce_hex, req.auth_tag_hex, req.ciphertext_b64)
        if any(field is not None for field in env_fields):
            raw_ct = validate_e2ee_envelope(
                nonce_hex=req.nonce_hex or "",
                auth_tag_hex=req.auth_tag_hex or "",
                ciphertext_b64=req.ciphertext_b64 or "",
                zdr_enforced=True,
            )
            nonce_clean = (req.nonce_hex or "").strip().lower()
            tag_clean = (req.auth_tag_hex or "").strip().lower()
            ct_clean = (req.ciphertext_b64 or "").strip()
            row.ciphertext_sha256 = hashlib.sha256(raw_ct).hexdigest()
            if req.mls_epoch is None:
                row.mls_epoch += 1
            session.add(
                E2eeMlsEnvelopeF68(
                    id=f"env-{uuid.uuid4().hex[:12]}",
                    vault_id=row.id,
                    tenant_id=tenant_id,
                    epoch=row.mls_epoch,
                    nonce_hex=nonce_clean,
                    auth_tag_hex=tag_clean,
                    ciphertext_b64=ct_clean,
                    envelope_sha256=compute_envelope_sha256(
                        nonce_clean, tag_clean, ct_clean
                    ),
                    created_at=now_iso,
                )
            )

        canonical = json.dumps(
            {
                "deck_id": row.deck_id,
                "vault_name": row.vault_name,
                "mls_group_id": row.mls_group_id,
                "mls_epoch": row.mls_epoch,
                "cipher_suite": row.cipher_suite,
                "zdr_enforced": row.zdr_enforced,
                "ciphertext_sha256": row.ciphertext_sha256,
            },
            sort_keys=True,
        )
        row.payload_hash = hashlib.sha256(canonical.encode()).hexdigest()
        row.audit_checksum = compute_hmac_checksum(
            row.tenant_id, row.idempotency_key, row.status, row.payload_hash
        )
        row.version += 1
        row.updated_at = now_iso
        await session.commit()
        await session.refresh(row)
        return cls._serialize(row)

    @classmethod
    async def delete_item(
        cls, session: AsyncSession, *, tenant_id: str, item_id: str
    ) -> dict[str, Any]:
        BREAKER.check(tenant_id)
        LIMITER.consume(tenant_id)
        row = (
            await session.execute(
                select(E2eeBoardVaultF68).where(
                    E2eeBoardVaultF68.tenant_id == tenant_id,
                    E2eeBoardVaultF68.id == item_id,
                )
            )
        ).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="E2EE board vault not found")
        await session.execute(
            delete(E2eeMlsEnvelopeF68).where(
                E2eeMlsEnvelopeF68.tenant_id == tenant_id,
                E2eeMlsEnvelopeF68.vault_id == item_id,
            )
        )
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "id": item_id}
