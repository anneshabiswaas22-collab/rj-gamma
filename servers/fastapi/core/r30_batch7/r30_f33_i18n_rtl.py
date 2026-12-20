"""Layer 2 production domain engine for R30-F33 (Full i18n, RTL & Regional Compliance Pack)."""

from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal

from models.sql.r30_f33_i18n_rtl import (
    RjGammaI18nMessageKeysF33,
    RjGammaI18nOverrideBundlesF33,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA_VERSION = "contracts.pdf.ops.http.v1"
EVENT_TYPE = "com.atelier.r30.full_i18n_rtl_regional_compliance_pack.v1"
MAX_GZIP_BUNDLE_BYTES = 15360  # Strictly < 15KB SLA per locale bundle
RTL_LOCALE_PREFIXES: frozenset[str] = frozenset({"ar", "he", "fa", "ur"})

ComplianceRegion = Literal["GDPR", "DPDP", "CCPA", "LGPD"]
BundleStatus = Literal["DRAFT", "ACTIVE", "ARCHIVED"]
TextDirection = Literal["ltr", "rtl"]

REGIONAL_COMPLIANCE_METADATA: dict[str, dict[str, Any]] = {
    "GDPR": {
        "framework": "EU General Data Protection Regulation (2016/679)",
        "data_residency": "EU-EEA",
        "consent_required": True,
        "dpo_contact_required": True,
        "retention_days": 365,
    },
    "DPDP": {
        "framework": "India Digital Personal Data Protection Act 2023",
        "data_residency": "IN",
        "consent_required": True,
        "dpo_contact_required": True,
        "retention_days": 365,
    },
    "CCPA": {
        "framework": "California Consumer Privacy Act / CPRA",
        "data_residency": "US-CA",
        "consent_required": False,
        "dpo_contact_required": False,
        "retention_days": 730,
    },
    "LGPD": {
        "framework": "Brazil Lei Geral de Protecao de Dados",
        "data_residency": "BR",
        "consent_required": True,
        "dpo_contact_required": True,
        "retention_days": 365,
    },
}


class F33DomainError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _signing_secret() -> bytes:
    env_mode = (
        os.getenv("ENVIRONMENT")
        or os.getenv("APP_ENV")
        or os.getenv("ENV")
        or ""
    ).strip().lower()
    raw = os.getenv("RJ_GAMMA_SIGNING_SECRET") or os.getenv("RJ_GAMMA_AUTH_SECRET")
    if raw and len(raw.strip()) >= 16:
        return raw.strip().encode("utf-8")
    if env_mode == "production":
        raise F33DomainError(
            500,
            "R30_F33_SECRET_UNCONFIGURED",
            "RJ_GAMMA_SIGNING_SECRET is required in production.",
        )
    return b"rj-gamma-dev-nonprod-f33-key-32b"


def compute_hmac_checksum(
    tenant_id: str,
    idempotency_key: str,
    status: str,
    bundle_sha256: str,
) -> str:
    msg = f"{tenant_id}|{idempotency_key}|{status}|{bundle_sha256}".encode()
    return hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_checksum(
    expected: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    bundle_sha256: str,
) -> bool:
    actual = compute_hmac_checksum(tenant_id, idempotency_key, status, bundle_sha256)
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


F33_CIRCUIT_BREAKER = TenantCircuitBreaker()
F33_RATE_LIMITER = TenantTokenBucketLimiter()


class I18nBundleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locale: str = Field(min_length=2, max_length=32)
    compliance_region: ComplianceRegion = "GDPR"
    status: BundleStatus = "ACTIVE"
    messages: dict[str, str] = Field(min_length=1, max_length=500)


class I18nBundlePatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    status: BundleStatus | None = None
    compliance_region: ComplianceRegion | None = None
    messages: dict[str, str] | None = None


def detect_text_direction(locale: str) -> TextDirection:
    normalized = locale.strip().lower().replace("_", "-")
    primary_subtag = normalized.split("-", 1)[0]
    if primary_subtag in RTL_LOCALE_PREFIXES:
        return "rtl"
    return "ltr"


def validate_icu_template(msg_key: str, template: str) -> None:
    """Validate balanced ICU MessageFormat braces and reject empty placeholders."""
    if not msg_key or not msg_key.strip():
        raise F33DomainError(
            400,
            "R30_F33_INVALID_KEY",
            "Message key must not be empty.",
        )

    depth = 0
    in_quote = False
    i = 0
    n = len(template)
    brace_start_idx = -1

    while i < n:
        ch = template[i]
        if ch == "'":
            if i + 1 < n and template[i + 1] == "'":
                i += 2
                continue
            in_quote = not in_quote
            i += 1
            continue
        if not in_quote:
            if ch == "{":
                if depth == 0:
                    brace_start_idx = i
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    raise F33DomainError(
                        400,
                        "R30_F33_INVALID_ICU",
                        f"Unmatched closing brace in ICU message '{msg_key}'.",
                        {"msg_key": msg_key, "position": i},
                    )
                if depth == 0 and brace_start_idx >= 0:
                    inner = template[brace_start_idx + 1 : i].strip()
                    if not inner:
                        raise F33DomainError(
                            400,
                            "R30_F33_INVALID_ICU",
                            f"Empty ICU placeholder in message '{msg_key}'.",
                            {"msg_key": msg_key, "position": brace_start_idx},
                        )
                    brace_start_idx = -1
        i += 1

    if depth != 0:
        raise F33DomainError(
            400,
            "R30_F33_INVALID_ICU",
            f"Unbalanced ICU braces in message '{msg_key}': missing closing '}}'.",
            {"msg_key": msg_key, "unclosed_braces": depth},
        )


def validate_messages_map(messages: dict[str, str]) -> None:
    if not messages:
        raise F33DomainError(
            400,
            "R30_F33_EMPTY_MESSAGES",
            "At least one i18n message key is required.",
        )
    for k, v in messages.items():
        validate_icu_template(k, v)


def build_gzip_locale_bundle(
    *,
    locale: str,
    text_direction: str,
    compliance_region: str,
    messages: dict[str, str],
) -> tuple[bytes, int, str]:
    """Serialize locale pack to deterministic gzip bytes and enforce < 15KB SLA."""
    envelope = {
        "schema_version": SCHEMA_VERSION,
        "locale": locale,
        "text_direction": text_direction,
        "compliance_region": compliance_region,
        "compliance": REGIONAL_COMPLIANCE_METADATA[compliance_region],
        "messages": dict(sorted(messages.items())),
    }
    raw_bytes = json.dumps(
        envelope,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    gz_bytes = gzip.compress(raw_bytes, compresslevel=9, mtime=0)
    gz_size = len(gz_bytes)
    if gz_size >= MAX_GZIP_BUNDLE_BYTES:
        raise F33DomainError(
            400,
            "R30_F33_BUNDLE_SIZE_EXCEEDED",
            f"Gzipped locale bundle ({gz_size} bytes) must be strictly under {MAX_GZIP_BUNDLE_BYTES} bytes.",
            {"gzip_bytes": gz_size, "max_gzip_bytes": MAX_GZIP_BUNDLE_BYTES},
        )
    digest = hashlib.sha256(gz_bytes).hexdigest()
    return gz_bytes, gz_size, digest


def build_cloudevent(
    event_id: str,
    tenant_id: str,
    subject: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"/rj_gamma/tenants/{tenant_id}/r30_f33",
        "type": EVENT_TYPE,
        "subject": subject,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def _serialize_bundle(
    bundle: RjGammaI18nOverrideBundlesF33,
    keys: list[RjGammaI18nMessageKeysF33],
) -> dict[str, Any]:
    messages: dict[str, str] = json.loads(bundle.messages_json)
    return {
        "schema_version": SCHEMA_VERSION,
        "id": bundle.id,
        "bundle_id": bundle.id,
        "tenant_id": bundle.tenant_id,
        "status": bundle.status,
        "version": bundle.version,
        "locale": bundle.locale,
        "text_direction": bundle.text_direction,
        "compliance_region": bundle.compliance_region,
        "compliance": REGIONAL_COMPLIANCE_METADATA.get(bundle.compliance_region, {}),
        "messages": messages,
        "message_keys": [
            {
                "id": k.id,
                "msg_key": k.msg_key,
                "icu_template": k.icu_template,
                "validated": k.validated,
            }
            for k in keys
        ],
        "gzip_bytes": bundle.gzip_bytes,
        "max_gzip_bytes": MAX_GZIP_BUNDLE_BYTES,
        "sla_ok": bundle.gzip_bytes < MAX_GZIP_BUNDLE_BYTES,
        "bundle_sha256": bundle.bundle_sha256,
        "audit_checksum": bundle.audit_checksum,
        "degraded_fallback_used": bundle.degraded_fallback_used,
        "cloudevent": build_cloudevent(
            f"evt-{bundle.id}-v{bundle.version}",
            bundle.tenant_id,
            bundle.id,
            {
                "bundle_id": bundle.id,
                "locale": bundle.locale,
                "text_direction": bundle.text_direction,
                "compliance_region": bundle.compliance_region,
                "gzip_bytes": bundle.gzip_bytes,
            },
        ),
        "created_at": bundle.created_at,
        "updated_at": bundle.updated_at,
    }


class I18nRtlComplianceService:
    async def create_bundle(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        idempotency_key: str,
        req: I18nBundleCreateRequest,
    ) -> tuple[dict[str, Any], bool]:
        if not F33_RATE_LIMITER.allow(tenant_id):
            raise F33DomainError(
                429,
                "R30_F33_RATE_LIMITED",
                "Per-tenant i18n bundle rate limit exceeded.",
            )

        existing = (
            await session.execute(
                select(RjGammaI18nOverrideBundlesF33).where(
                    RjGammaI18nOverrideBundlesF33.tenant_id == tenant_id,
                    RjGammaI18nOverrideBundlesF33.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            keys = (
                await session.execute(
                    select(RjGammaI18nMessageKeysF33).where(
                        RjGammaI18nMessageKeysF33.tenant_id == tenant_id,
                        RjGammaI18nMessageKeysF33.bundle_id == existing.id,
                    )
                )
            ).scalars().all()
            return _serialize_bundle(existing, list(keys)), False

        locale_norm = req.locale.strip()
        text_direction = detect_text_direction(locale_norm)
        validate_messages_map(req.messages)

        degraded = F33_CIRCUIT_BREAKER.is_open(tenant_id)
        _gz_bytes, gz_size, bundle_sha256 = build_gzip_locale_bundle(
            locale=locale_norm,
            text_direction=text_direction,
            compliance_region=req.compliance_region,
            messages=req.messages,
        )

        checksum = compute_hmac_checksum(
            tenant_id,
            idempotency_key,
            req.status,
            bundle_sha256,
        )
        now_iso = datetime.now(UTC).isoformat()
        bundle_id = f"i18n-{uuid.uuid4().hex[:12]}"
        messages_json = json.dumps(
            dict(sorted(req.messages.items())),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

        bundle = RjGammaI18nOverrideBundlesF33(
            id=bundle_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=req.status,
            version=1,
            locale=locale_norm,
            text_direction=text_direction,
            compliance_region=req.compliance_region,
            messages_json=messages_json,
            gzip_bytes=gz_size,
            bundle_sha256=bundle_sha256,
            audit_checksum=checksum,
            degraded_fallback_used=degraded,
            created_at=now_iso,
            updated_at=now_iso,
        )
        session.add(bundle)

        orm_keys: list[RjGammaI18nMessageKeysF33] = []
        for idx, (msg_key, icu_template) in enumerate(sorted(req.messages.items())):
            row = RjGammaI18nMessageKeysF33(
                id=f"mk-{bundle_id}-{idx}",
                bundle_id=bundle_id,
                tenant_id=tenant_id,
                msg_key=msg_key,
                icu_template=icu_template,
                validated=True,
                created_at=now_iso,
            )
            session.add(row)
            orm_keys.append(row)

        await session.commit()
        return _serialize_bundle(bundle, orm_keys), True

    async def list_bundles(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaI18nOverrideBundlesF33).where(
                    RjGammaI18nOverrideBundlesF33.tenant_id == tenant_id
                )
            )
        ).scalars().all()
        return [_serialize_bundle(r, []) for r in rows]

    async def get_bundle(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        bundle_id: str,
    ) -> dict[str, Any]:
        bundle = (
            await session.execute(
                select(RjGammaI18nOverrideBundlesF33).where(
                    RjGammaI18nOverrideBundlesF33.id == bundle_id,
                    RjGammaI18nOverrideBundlesF33.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if bundle is None:
            raise F33DomainError(
                404,
                "R30_F33_NOT_FOUND",
                f"i18n bundle '{bundle_id}' not found.",
            )
        keys = (
            await session.execute(
                select(RjGammaI18nMessageKeysF33).where(
                    RjGammaI18nMessageKeysF33.tenant_id == tenant_id,
                    RjGammaI18nMessageKeysF33.bundle_id == bundle_id,
                )
            )
        ).scalars().all()
        return _serialize_bundle(bundle, list(keys))

    async def patch_bundle(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        bundle_id: str,
        req: I18nBundlePatchRequest,
    ) -> dict[str, Any]:
        bundle = (
            await session.execute(
                select(RjGammaI18nOverrideBundlesF33).where(
                    RjGammaI18nOverrideBundlesF33.id == bundle_id,
                    RjGammaI18nOverrideBundlesF33.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if bundle is None:
            raise F33DomainError(
                404,
                "R30_F33_NOT_FOUND",
                f"i18n bundle '{bundle_id}' not found.",
            )
        if bundle.version != req.expected_version:
            raise F33DomainError(
                409,
                "R30_F33_VERSION_CONFLICT",
                f"Expected version {req.expected_version}, found {bundle.version}.",
            )

        if req.status is not None:
            bundle.status = req.status
        if req.compliance_region is not None:
            bundle.compliance_region = req.compliance_region

        current_messages: dict[str, str] = json.loads(bundle.messages_json)
        if req.messages is not None:
            validate_messages_map(req.messages)
            current_messages = dict(sorted(req.messages.items()))
            bundle.messages_json = json.dumps(
                current_messages,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )

        _gz_bytes, gz_size, bundle_sha256 = build_gzip_locale_bundle(
            locale=bundle.locale,
            text_direction=bundle.text_direction,
            compliance_region=bundle.compliance_region,
            messages=current_messages,
        )
        now_iso = datetime.now(UTC).isoformat()

        if req.messages is not None:
            await session.execute(
                delete(RjGammaI18nMessageKeysF33).where(
                    RjGammaI18nMessageKeysF33.tenant_id == tenant_id,
                    RjGammaI18nMessageKeysF33.bundle_id == bundle_id,
                )
            )
            for idx, (msg_key, icu_template) in enumerate(current_messages.items()):
                session.add(
                    RjGammaI18nMessageKeysF33(
                        id=f"mk-{bundle_id}-v{bundle.version + 1}-{idx}",
                        bundle_id=bundle_id,
                        tenant_id=tenant_id,
                        msg_key=msg_key,
                        icu_template=icu_template,
                        validated=True,
                        created_at=now_iso,
                    )
                )

        bundle.gzip_bytes = gz_size
        bundle.bundle_sha256 = bundle_sha256
        bundle.version += 1
        bundle.updated_at = now_iso
        bundle.audit_checksum = compute_hmac_checksum(
            tenant_id,
            bundle.idempotency_key,
            bundle.status,
            bundle.bundle_sha256,
        )
        session.add(bundle)
        await session.commit()
        return await self.get_bundle(session, tenant_id=tenant_id, bundle_id=bundle_id)

    async def build_bundle_download(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        bundle_id: str,
    ) -> tuple[bytes, str, str]:
        bundle = (
            await session.execute(
                select(RjGammaI18nOverrideBundlesF33).where(
                    RjGammaI18nOverrideBundlesF33.id == bundle_id,
                    RjGammaI18nOverrideBundlesF33.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if bundle is None:
            raise F33DomainError(
                404,
                "R30_F33_NOT_FOUND",
                f"i18n bundle '{bundle_id}' not found.",
            )
        messages: dict[str, str] = json.loads(bundle.messages_json)
        gz_bytes, _gz_size, digest = build_gzip_locale_bundle(
            locale=bundle.locale,
            text_direction=bundle.text_direction,
            compliance_region=bundle.compliance_region,
            messages=messages,
        )
        filename = f"{bundle.locale}-{bundle.id}.json.gz"
        return gz_bytes, digest, filename

    async def delete_bundle(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        bundle_id: str,
    ) -> dict[str, Any]:
        bundle = (
            await session.execute(
                select(RjGammaI18nOverrideBundlesF33).where(
                    RjGammaI18nOverrideBundlesF33.id == bundle_id,
                    RjGammaI18nOverrideBundlesF33.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if bundle is None:
            raise F33DomainError(
                404,
                "R30_F33_NOT_FOUND",
                f"i18n bundle '{bundle_id}' not found.",
            )
        await session.execute(
            delete(RjGammaI18nMessageKeysF33).where(
                RjGammaI18nMessageKeysF33.tenant_id == tenant_id,
                RjGammaI18nMessageKeysF33.bundle_id == bundle_id,
            )
        )
        await session.delete(bundle)
        await session.commit()
        return {"deleted": True, "bundle_id": bundle_id, "schema_version": SCHEMA_VERSION}
