"""Layer 2 production domain engine for R30-F16 (Frozen v1.0 OpenAPI/gRPC & Typed Client SDKs)."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f16_sdk_grants import (
    RjGammaApiKeyGrantF16,
    RjGammaSdkArtifactF16,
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

SCHEMA_VERSION = "internal.core.v1"
EVENT_TYPE = "com.atelier.r30.frozen_v1_0_openapi_grpc_typed_client_sdks.v1"
EVENT_SOURCE = "/api/v2/rj_gamma/frozen-v1-0-openapi-grpc-typed-client-sdks"
FROZEN_CONTRACT_VERSION = "v1.0"
MAX_GATEWAY_SLA_MS = 15.0

SdkLanguage = Literal["typescript", "python", "go", "rust"]
SUPPORTED_LANGUAGES: tuple[SdkLanguage, ...] = ("typescript", "python", "go", "rust")

FROZEN_V1_0_SCHEMA: dict[str, str] = {
    "/v2/presentations.id": "string",
    "/v2/presentations.title": "string",
    "/v2/presentations.status": "string",
    "/v2/presentations.version": "integer",
    "/v2/exports.format": "string",
    "/grpc/rjgamma.v1.DeckService/GetDeck": "DeckResponse",
    "/grpc/rjgamma.v1.DeckService/ListDecks": "ListDecksResponse",
}

_LANGUAGE_PACKAGES: dict[str, dict[str, str]] = {
    "typescript": {
        "package_name": "@rj-gamma/sdk-v1",
        "entry_file": "src/index.ts",
        "client_class": "RjGammaV1Client",
        "toolchain": "openapi-typescript+connect-es",
    },
    "python": {
        "package_name": "rj-gamma-sdk-v1",
        "entry_file": "rj_gamma_sdk/client.py",
        "client_class": "RjGammaV1Client",
        "toolchain": "pydantic-v2+grpcio",
    },
    "go": {
        "package_name": "github.com/rj-gamma/sdk-go/v1",
        "entry_file": "client.go",
        "client_class": "Client",
        "toolchain": "oapi-codegen+protoc-gen-go-grpc",
    },
    "rust": {
        "package_name": "rj-gamma-sdk-v1",
        "entry_file": "src/lib.rs",
        "client_class": "RjGammaV1Client",
        "toolchain": "progenitor+tonic",
    },
}

F16_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
F16_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(failure_threshold=5, window_seconds=30.0)


class F16DomainError(Exception):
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


class SdkGrantCreateRequest(BaseModel):
    sdk_language: SdkLanguage = "typescript"
    contract_version: str = Field(default=FROZEN_CONTRACT_VERSION, min_length=2, max_length=32)
    key_label: str = Field(default="default-sdk-key", min_length=2, max_length=64)
    scopes: list[str] = Field(default_factory=lambda: ["decks:read"], min_length=1, max_length=20)
    candidate_schema: dict[str, str] | None = None
    target_languages: list[SdkLanguage] | None = None


class SdkGrantPatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    status: Literal["ACTIVE", "ROTATED", "REVOKED", "DEGRADED_FALLBACK"] | None = None
    scopes: list[str] | None = Field(default=None, min_length=1, max_length=20)
    candidate_schema: dict[str, str] | None = None


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def canonical_schema_sha256(schema: dict[str, str]) -> str:
    """Compute deterministic SHA-256 lock hash for a canonical contract schema map."""
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


FROZEN_V1_0_SHA256 = canonical_schema_sha256(FROZEN_V1_0_SCHEMA)


def check_frozen_schema_compatibility(
    candidate_schema: dict[str, str],
    frozen_schema: dict[str, str] | None = None,
) -> tuple[bool, list[dict[str, str]]]:
    """Verify candidate schema introduces zero breaking mutations against frozen v1.0.

    Removals and type changes are breaking (rejected with HTTP 409). Additive fields
    are permitted as backward-compatible extensions.
    """
    baseline = frozen_schema if frozen_schema is not None else FROZEN_V1_0_SCHEMA
    breaking_changes: list[dict[str, str]] = []
    for key in sorted(baseline):
        if key not in candidate_schema:
            breaking_changes.append(
                {
                    "change_type": "FIELD_REMOVED",
                    "path_key": key,
                    "expected_type": baseline[key],
                    "actual_type": "MISSING",
                }
            )
        elif candidate_schema[key] != baseline[key]:
            breaking_changes.append(
                {
                    "change_type": "FIELD_TYPE_MUTATED",
                    "path_key": key,
                    "expected_type": baseline[key],
                    "actual_type": candidate_schema[key],
                }
            )
    return len(breaking_changes) == 0, breaking_changes


def generate_sdk_manifest(
    *,
    language: SdkLanguage,
    contract_version: str,
    schema_sha256: str,
    endpoints: list[str],
) -> dict[str, Any]:
    """Generate deterministic schema-first typed client SDK codegen manifest."""
    meta = _LANGUAGE_PACKAGES[language]
    sorted_endpoints = sorted(endpoints)
    manifest = {
        "language": language,
        "package_name": meta["package_name"],
        "entry_file": meta["entry_file"],
        "client_class": meta["client_class"],
        "toolchain": meta["toolchain"],
        "contract_version": contract_version,
        "schema_sha256": schema_sha256,
        "typed_operations": sorted_endpoints,
        "operation_count": len(sorted_endpoints),
    }
    digest = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    manifest["manifest_sha256"] = digest
    return manifest


def issue_scoped_api_key_digest(
    *,
    tenant_id: str,
    grant_id: str,
    scopes: list[str],
) -> dict[str, str]:
    """Mint a CSPRNG scoped API key and return only its non-reversible digests."""
    raw_token = f"rjg_v1_{secrets.token_urlsafe(24)}"
    token_sha256 = hashlib.sha256(raw_token.encode()).hexdigest()
    secret = get_validated_signing_secret()
    binding = json.dumps(
        {
            "tenant_id": tenant_id,
            "grant_id": grant_id,
            "scopes": sorted(set(scopes)),
            "token_sha256": token_sha256,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    token_hmac = hmac.new(secret, binding, hashlib.sha256).hexdigest()
    return {
        "key_prefix": raw_token[:14],
        "token_sha256": token_sha256,
        "token_hmac_sha256": token_hmac,
    }


def _compute_audit_checksum(
    tenant_id: str,
    grant_id: str,
    version: int,
    payload: dict[str, Any],
) -> str:
    secret = get_validated_signing_secret()
    canonical = json.dumps(
        {
            "tenant_id": tenant_id,
            "grant_id": grant_id,
            "version": version,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def verify_audit_checksum(row: RjGammaApiKeyGrantF16) -> bool:
    expected = _compute_audit_checksum(
        row.tenant_id,
        row.id,
        row.version,
        json.loads(row.payload_json),
    )
    return hmac.compare_digest(expected, row.audit_checksum)


def _request_hash(req: SdkGrantCreateRequest) -> str:
    canonical = json.dumps(
        req.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


def _serialize_artifact(row: RjGammaSdkArtifactF16) -> dict[str, Any]:
    return {
        "artifact_id": row.id,
        "grant_id": row.grant_id,
        "tenant_id": row.tenant_id,
        "language": row.language,
        "package_name": row.package_name,
        "schema_sha256": row.schema_sha256,
        "codegen_manifest": json.loads(row.codegen_manifest_json),
        "created_at": row.created_at,
    }


class FrozenSdkGrantService:
    """Service layer enforcing frozen v1.0 schema lock, scoped digests, and SLA."""

    def __init__(self) -> None:
        self._degraded_tenants: set[str] = set()

    def set_degraded_mode(self, tenant_id: str, degraded: bool) -> None:
        if degraded:
            self._degraded_tenants.add(tenant_id)
        else:
            self._degraded_tenants.discard(tenant_id)

    def _is_degraded(self, tenant_id: str, force_degraded: bool) -> bool:
        return (
            force_degraded
            or tenant_id in self._degraded_tenants
            or F16_CIRCUIT_BREAKER.is_open(tenant_id)
        )

    def _serialize(
        self,
        row: RjGammaApiKeyGrantF16,
        artifacts: list[RjGammaSdkArtifactF16] | None = None,
    ) -> dict[str, Any]:
        payload = json.loads(row.payload_json)
        data = {
            "schema_version": SCHEMA_VERSION,
            "grant_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "status": row.status,
            "version": row.version,
            "sdk_language": row.sdk_language,
            "contract_version": row.contract_version,
            "frozen_schema_sha256": FROZEN_V1_0_SHA256,
            "audit_checksum": row.audit_checksum,
            "checksum_valid": verify_audit_checksum(row),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            **payload,
        }
        if artifacts is not None:
            data["artifacts"] = [_serialize_artifact(a) for a in artifacts]
        return data

    def _enforce_schema_lock(
        self,
        *,
        contract_version: str,
        candidate_schema: dict[str, str] | None,
    ) -> tuple[dict[str, str], str]:
        if candidate_schema is None:
            return FROZEN_V1_0_SCHEMA, FROZEN_V1_0_SHA256
        if contract_version == FROZEN_CONTRACT_VERSION:
            compatible, breaking = check_frozen_schema_compatibility(candidate_schema)
            if not compatible:
                raise F16DomainError(
                    "R30_FROZEN_SCHEMA_MUTATION",
                    "Breaking schema mutation rejected on frozen v1.0 contract.",
                    409,
                    {"breaking_changes": breaking, "frozen_schema_sha256": FROZEN_V1_0_SHA256},
                )
        return candidate_schema, canonical_schema_sha256(candidate_schema)

    async def _load_artifacts(
        self,
        session: AsyncSession,
        tenant_id: str,
        grant_id: str,
    ) -> list[RjGammaSdkArtifactF16]:
        rows = (
            await session.execute(
                select(RjGammaSdkArtifactF16)
                .where(
                    RjGammaSdkArtifactF16.tenant_id == tenant_id,
                    RjGammaSdkArtifactF16.grant_id == grant_id,
                )
                .order_by(RjGammaSdkArtifactF16.language.asc())
            )
        ).scalars().all()
        return list(rows)

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: SdkGrantCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        req_hash = _request_hash(req)
        existing = (
            await session.execute(
                select(RjGammaApiKeyGrantF16).where(
                    RjGammaApiKeyGrantF16.tenant_id == tenant_id,
                    RjGammaApiKeyGrantF16.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F16DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with different payload.",
                    409,
                )
            artifacts = await self._load_artifacts(session, tenant_id, existing.id)
            return self._serialize(existing, artifacts), False

        t0 = time.perf_counter()
        active_schema, schema_sha256 = self._enforce_schema_lock(
            contract_version=req.contract_version,
            candidate_schema=req.candidate_schema,
        )
        degraded = self._is_degraded(tenant_id, force_degraded)
        status = "DEGRADED_FALLBACK" if degraded else "ACTIVE"
        languages = (
            [req.sdk_language]
            if degraded
            else list(dict.fromkeys(req.target_languages or [req.sdk_language]))
        )

        grant_id = f"f16_{uuid.uuid4().hex[:16]}"
        now = _utc_now()
        scopes = sorted(set(req.scopes))
        digest_info = issue_scoped_api_key_digest(
            tenant_id=tenant_id,
            grant_id=grant_id,
            scopes=scopes,
        )
        endpoints = sorted(active_schema.keys())

        artifact_rows: list[RjGammaSdkArtifactF16] = []
        for lang in languages:
            manifest = generate_sdk_manifest(
                language=lang,
                contract_version=req.contract_version,
                schema_sha256=schema_sha256,
                endpoints=endpoints,
            )
            artifact_rows.append(
                RjGammaSdkArtifactF16(
                    id=f"f16_art_{uuid.uuid4().hex[:14]}",
                    grant_id=grant_id,
                    tenant_id=tenant_id,
                    language=lang,
                    package_name=manifest["package_name"],
                    schema_sha256=schema_sha256,
                    codegen_manifest_json=json.dumps(manifest, sort_keys=True),
                    created_at=now,
                )
            )

        validation_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=EVENT_SOURCE,
            subject=grant_id,
            tenant_id=tenant_id,
            data={
                "sdk_language": req.sdk_language,
                "contract_version": req.contract_version,
                "schema_sha256": schema_sha256,
                "artifact_languages": languages,
                "status": status,
            },
        )
        payload = {
            "key_label": req.key_label,
            "scopes": scopes,
            "schema_sha256": schema_sha256,
            "key_digest": digest_info,
            "validation_ms": validation_ms,
            "sla_within_15ms": validation_ms <= MAX_GATEWAY_SLA_MS,
            "degraded_fallback": degraded,
            "cloudevent": cloudevent,
        }
        row = RjGammaApiKeyGrantF16(
            id=grant_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=status,
            version=1,
            sdk_language=req.sdk_language,
            contract_version=req.contract_version,
            payload_json=json.dumps(payload, sort_keys=True),
            audit_checksum=_compute_audit_checksum(tenant_id, grant_id, 1, payload),
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        for art in artifact_rows:
            session.add(art)
        await session.commit()
        return self._serialize(row, artifact_rows), True

    async def list_grants(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaApiKeyGrantF16)
                .where(
                    RjGammaApiKeyGrantF16.tenant_id == tenant_id,
                    RjGammaApiKeyGrantF16.status != "DELETED",
                )
                .order_by(RjGammaApiKeyGrantF16.created_at.desc())
            )
        ).scalars().all()
        results: list[dict[str, Any]] = []
        for row in rows:
            artifacts = await self._load_artifacts(session, tenant_id, row.id)
            results.append(self._serialize(row, artifacts))
        return results

    async def get_grant(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        grant_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaApiKeyGrantF16).where(
                    RjGammaApiKeyGrantF16.id == grant_id,
                    RjGammaApiKeyGrantF16.tenant_id == tenant_id,
                    RjGammaApiKeyGrantF16.status != "DELETED",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F16DomainError("R30_NOT_FOUND", "API key grant not found.", 404)
        artifacts = await self._load_artifacts(session, tenant_id, row.id)
        return self._serialize(row, artifacts)

    async def patch_grant(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        grant_id: str,
        req: SdkGrantPatchRequest,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaApiKeyGrantF16).where(
                    RjGammaApiKeyGrantF16.id == grant_id,
                    RjGammaApiKeyGrantF16.tenant_id == tenant_id,
                    RjGammaApiKeyGrantF16.status != "DELETED",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F16DomainError("R30_NOT_FOUND", "API key grant not found.", 404)
        if row.version != req.expected_version:
            raise F16DomainError(
                "R30_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {row.version}.",
                409,
            )

        payload = json.loads(row.payload_json)
        if req.candidate_schema is not None:
            _, new_sha256 = self._enforce_schema_lock(
                contract_version=row.contract_version,
                candidate_schema=req.candidate_schema,
            )
            payload["schema_sha256"] = new_sha256
        if req.scopes is not None:
            payload["scopes"] = sorted(set(req.scopes))
        if req.status is not None:
            row.status = req.status
            if req.status == "ROTATED":
                payload["key_digest"] = issue_scoped_api_key_digest(
                    tenant_id=tenant_id,
                    grant_id=row.id,
                    scopes=payload["scopes"],
                )

        row.version += 1
        row.updated_at = _utc_now()
        row.payload_json = json.dumps(payload, sort_keys=True)
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id,
            row.id,
            row.version,
            payload,
        )
        await session.commit()
        artifacts = await self._load_artifacts(session, tenant_id, row.id)
        return self._serialize(row, artifacts)

    async def delete_grant_preserving_artifacts(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        grant_id: str,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(RjGammaApiKeyGrantF16).where(
                    RjGammaApiKeyGrantF16.id == grant_id,
                    RjGammaApiKeyGrantF16.tenant_id == tenant_id,
                    RjGammaApiKeyGrantF16.status != "DELETED",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F16DomainError("R30_NOT_FOUND", "API key grant not found.", 404)
        row.status = "DELETED"
        row.version += 1
        row.updated_at = _utc_now()
        row.audit_checksum = _compute_audit_checksum(
            row.tenant_id,
            row.id,
            row.version,
            json.loads(row.payload_json),
        )
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "grant_id": grant_id,
            "tenant_id": tenant_id,
            "deleted": True,
            "artifacts_audit_preserved": True,
        }
