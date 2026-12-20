"""Layer 2 production domain logic for R30-F07 (Interactive Web Deck & Viewer Analytics).

Implements:
- CloudEvents 1.0 structured webhook envelope generation (`build_cloudevent`).
- Durable delivery queue (`rj_gamma_core_f07_deliveries`) with strict idempotency-key
  deduplication and zero duplicate side effects under retry.
- Bounded exponential backoff with jitter for transient delivery failures.
- Per-target, per-tenant sliding-window circuit breaker (`TenantSlidingWindowCircuitBreaker`).
- Fail-closed SSRF validation rejecting localhost, loopback, private, link-local,
  metadata, IPv4-mapped private/loopback, userinfo, and non-HTTPS URLs (422).
- HMAC-SHA256 tamper-evident audit checksums using validated environment secrets
  (zero hardcoded secrets, zero FNV-1a/MD5).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any, Literal
from urllib.parse import urlsplit

from models.sql.r30_f07_web_deck import (
    RjGammaCoreF07Delivery,
    RjGammaCoreF07State,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlmodel import SQLModel

from core.r30_batch1.r30_runtime_controls import (
    TenantSlidingWindowCircuitBreaker,
    build_cloudevent,
    get_validated_signing_secret,
)

SCHEMA_VERSION: Literal["internal.core.v1"] = "internal.core.v1"
EVENT_TYPE: Literal["com.atelier.r30.interactive_web_deck_viewer_analytics.v1"] = (
    "com.atelier.r30.interactive_web_deck_viewer_analytics.v1"
)
EVENT_SOURCE_PREFIX = "/rj_gamma/interactive-web-deck-viewer-analytics"
GENESIS_CHECKSUM = "0" * 64

_FORBIDDEN_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
        "169.254.169.254",
    }
)
_FORBIDDEN_HOST_SUFFIXES = (
    ".local",
    ".internal",
    ".localhost",
    ".localdomain",
    ".home.arpa",
)


class DeckStatus(str, Enum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"
    DEGRADED_FALLBACK = "DEGRADED_FALLBACK"


class DeliveryStatus(str, Enum):
    PENDING = "PENDING"
    DELIVERED = "DELIVERED"
    RETRY_SCHEDULED = "RETRY_SCHEDULED"
    DEAD_LETTERED = "DEAD_LETTERED"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"


class F07DomainError(Exception):
    """Structured domain error for R30-F07."""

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


def _seal_secret() -> bytes:
    return get_validated_signing_secret(
        "RJ_GAMMA_F07_SEAL_SECRET",
        "RJ_GAMMA_SIGNING_SECRET",
        "AUTH_SECRET_KEY",
    )


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_request_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def compute_hmac_audit_checksum(
    *,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload: dict[str, Any],
) -> str:
    msg = (
        f"{previous_checksum}|{tenant_id}|{idempotency_key}|{status}|"
        f"{_canonical_json(payload)}"
    ).encode()
    return hmac.new(_seal_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_audit_checksum(
    *,
    expected_checksum: str,
    previous_checksum: str,
    tenant_id: str,
    idempotency_key: str,
    status: str,
    payload: dict[str, Any],
) -> bool:
    computed = compute_hmac_audit_checksum(
        previous_checksum=previous_checksum,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        status=status,
        payload=payload,
    )
    return hmac.compare_digest(computed, expected_checksum)


def validate_ssrf_https_url(url: str) -> str:
    """Strictly validate webhook target URLs against SSRF and require HTTPS."""
    if not isinstance(url, str) or not url or len(url) > 1024:
        raise ValueError("R30_SSRF_BLOCKED: URL must be a non-empty string under 1024 characters")
    if any(ord(c) < 0x20 or ord(c) == 0x7F or c.isspace() for c in url):
        raise ValueError("R30_SSRF_BLOCKED: URL contains forbidden control or whitespace characters")

    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise ValueError("R30_SSRF_BLOCKED: only https:// webhook URLs are permitted")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ValueError("R30_SSRF_BLOCKED: userinfo in URL is forbidden")

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise ValueError("R30_SSRF_BLOCKED: URL hostname is missing")
    if host in _FORBIDDEN_HOSTS or host.endswith(_FORBIDDEN_HOST_SUFFIXES):
        raise ValueError(f"R30_SSRF_BLOCKED: forbidden host '{host}'")

    # Reject numeric IP literals (including IPv4, IPv6, IPv4-mapped IPv6) if non-global.
    raw_host = host.strip("[]")
    try:
        ip = ipaddress.ip_address(raw_host)
    except ValueError:
        # Also block shorthand integer or octal/hex IPv4 encodings like http://2130706433 or 0x7f000001.
        if raw_host.isdigit() or raw_host.startswith("0x"):
            raise ValueError(f"R30_SSRF_BLOCKED: numeric host encoding '{host}' is forbidden")
        if "." not in host:
            raise ValueError(f"R30_SSRF_BLOCKED: single-label host '{host}' is forbidden")
    else:
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
            or not ip.is_global
        ):
            raise ValueError(f"R30_SSRF_BLOCKED: forbidden non-public IP '{ip}'")
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            mapped = ip.ipv4_mapped
            if (
                mapped.is_private
                or mapped.is_loopback
                or mapped.is_link_local
                or mapped.is_reserved
                or mapped.is_unspecified
                or not mapped.is_global
            ):
                raise ValueError(f"R30_SSRF_BLOCKED: forbidden IPv4-mapped IP '{ip}'")

    return url


def target_origin_key(tenant_id: str, target_url: str) -> str:
    """Compute a per-tenant, per-target circuit breaker key."""
    parsed = urlsplit(target_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or 443
    return f"{tenant_id}::https://{host}:{port}"


def compute_exponential_jitter_backoff_seconds(
    attempt_count: int,
    *,
    base_seconds: float = 1.0,
    max_seconds: float = 60.0,
    jitter_ratio: float = 0.25,
) -> float:
    """Compute bounded exponential backoff with CSPRNG jitter in seconds."""
    attempt = max(1, int(attempt_count))
    exponential = min(max_seconds, base_seconds * (2 ** (attempt - 1)))
    max_jitter = exponential * max(0.0, min(jitter_ratio, 0.5))
    jitter = secrets.SystemRandom().uniform(0.0, max_jitter) if max_jitter > 0.0 else 0.0
    return round(min(max_seconds, exponential + jitter), 3)


class SlideAnalyticsMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slide_index: int = Field(ge=0, le=500)
    slide_title: str = Field(min_length=1, max_length=160)
    views: int = Field(default=0, ge=0, le=10_000_000)
    unique_viewers: int = Field(default=0, ge=0, le=10_000_000)
    avg_dwell_ms: int = Field(default=0, ge=0, le=86_400_000)
    cta_clicks: int = Field(default=0, ge=0, le=10_000_000)


class WebDeckCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=160)
    slug: str = Field(min_length=1, max_length=96, pattern=r"^[a-z0-9][a-z0-9\-_]{0,95}$")
    presentation_id: str = Field(min_length=1, max_length=128)
    webhook_url: str | None = Field(default=None, max_length=1024)
    target_status: Literal["DRAFT", "PUBLISHED"] = "PUBLISHED"
    slides: list[SlideAnalyticsMetric] = Field(default_factory=list, max_length=200)
    require_passcode: bool = False
    allow_downloads: bool = True

    @field_validator("webhook_url")
    @classmethod
    def _validate_webhook_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return validate_ssrf_https_url(v)


class WebDeckPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    status: DeckStatus | None = None
    webhook_url: str | None = Field(default=None, max_length=1024)
    slides: list[SlideAnalyticsMetric] | None = Field(default=None, max_length=200)
    require_passcode: bool | None = None
    allow_downloads: bool | None = None

    @field_validator("webhook_url")
    @classmethod
    def _validate_webhook_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return validate_ssrf_https_url(v)


class WebhookDispatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delivery_key: str | None = Field(default=None, min_length=1, max_length=128)
    target_url: str | None = Field(default=None, max_length=1024)
    viewer_session_id: str = Field(min_length=1, max_length=128)
    slide_index: int = Field(default=0, ge=0, le=500)
    dwell_ms: int = Field(default=0, ge=0, le=86_400_000)
    interaction_type: Literal["slide_view", "cta_click", "deck_complete", "share_open"] = "slide_view"
    max_attempts: int = Field(default=5, ge=1, le=10)
    simulate_failure: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("target_url")
    @classmethod
    def _validate_target_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return validate_ssrf_https_url(v)


def _summarize_analytics(slides: list[dict[str, Any]]) -> dict[str, Any]:
    total_views = sum(int(s.get("views", 0)) for s in slides)
    unique_viewers = max((int(s.get("unique_viewers", 0)) for s in slides), default=0)
    total_cta_clicks = sum(int(s.get("cta_clicks", 0)) for s in slides)
    avg_dwell_ms = (
        round(sum(int(s.get("avg_dwell_ms", 0)) for s in slides) / len(slides))
        if slides
        else 0
    )
    completion_rate = (
        round((int(slides[-1].get("views", 0)) / max(int(slides[0].get("views", 0)), 1)) * 100.0, 2)
        if slides and int(slides[0].get("views", 0)) > 0
        else 0.0
    )
    return {
        "slide_count": len(slides),
        "total_views": total_views,
        "unique_viewers": unique_viewers,
        "total_cta_clicks": total_cta_clicks,
        "avg_dwell_ms": avg_dwell_ms,
        "completion_rate_pct": min(100.0, completion_rate),
    }


DeliveryTransport = Callable[[str, dict[str, Any], dict[str, str]], tuple[bool, str | None]]


class InteractiveWebDeckService:
    """Per-tenant isolated R30-F07 service with durable CloudEvents delivery queue."""

    def __init__(
        self,
        *,
        circuit_failure_threshold: int = 5,
        circuit_window_seconds: float = 30.0,
        transport: DeliveryTransport | None = None,
    ) -> None:
        self._degraded_tenants: set[str] = set()
        self._circuit_breaker = TenantSlidingWindowCircuitBreaker(
            failure_threshold=circuit_failure_threshold,
            window_seconds=circuit_window_seconds,
        )
        self._transport = transport
        self._lock = threading.Lock()
        self._side_effect_counts: dict[str, int] = {}

    def set_tenant_degraded(self, tenant_id: str, degraded: bool) -> None:
        with self._lock:
            if degraded:
                self._degraded_tenants.add(tenant_id)
            else:
                self._degraded_tenants.discard(tenant_id)

    def is_tenant_degraded(self, tenant_id: str) -> bool:
        with self._lock:
            return tenant_id in self._degraded_tenants

    def is_target_circuit_open(self, tenant_id: str, target_url: str) -> bool:
        return self._circuit_breaker.is_open(target_origin_key(tenant_id, target_url))

    def target_failure_count(self, tenant_id: str, target_url: str) -> int:
        return self._circuit_breaker.failure_count(target_origin_key(tenant_id, target_url))

    def reset_circuit_breaker(self, tenant_id: str | None = None, target_url: str | None = None) -> None:
        if tenant_id is not None and target_url is not None:
            self._circuit_breaker.reset(target_origin_key(tenant_id, target_url))
        else:
            self._circuit_breaker.reset(None)

    def get_side_effect_count(self, delivery_id: str) -> int:
        with self._lock:
            return self._side_effect_counts.get(delivery_id, 0)

    def _record_side_effect(self, delivery_id: str) -> int:
        with self._lock:
            count = self._side_effect_counts.get(delivery_id, 0) + 1
            self._side_effect_counts[delivery_id] = count
            return count

    async def create_or_replay(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
        req: WebDeckCreateRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        started = time.perf_counter()
        req_dict = req.model_dump(mode="json")
        req_hash = compute_request_hash(req_dict)

        existing = (
            await session.execute(
                select(RjGammaCoreF07State).where(
                    RjGammaCoreF07State.tenant_id == tenant_id,
                    RjGammaCoreF07State.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not hmac.compare_digest(existing.request_hash, req_hash):
                raise F07DomainError(
                    "R30_IDEMPOTENCY_CONFLICT",
                    "Idempotency-Key reused with a conflicting payload hash.",
                    409,
                )
            deliveries = await self._load_deliveries(session=session, tenant_id=tenant_id, deck_id=existing.id)
            return (
                self._serialize_deck(
                    existing,
                    deliveries=deliveries,
                    latency_ms=(time.perf_counter() - started) * 1000.0,
                ),
                False,
            )

        degraded = force_degraded or self.is_tenant_degraded(tenant_id)
        final_status = DeckStatus.DEGRADED_FALLBACK.value if degraded else req.target_status
        now = datetime.now(UTC).isoformat()
        deck_id = f"f07_{uuid.uuid4().hex[:16]}"
        slides_data = [s.model_dump(mode="json") for s in req.slides]
        payload_doc: dict[str, Any] = {
            "title": req.title,
            "slug": req.slug,
            "presentation_id": req.presentation_id,
            "webhook_url": req.webhook_url,
            "require_passcode": req.require_passcode,
            "allow_downloads": req.allow_downloads,
            "degraded_fallback_used": degraded,
            "slides": slides_data,
            "analytics": _summarize_analytics(slides_data),
        }
        checksum = compute_hmac_audit_checksum(
            previous_checksum=GENESIS_CHECKSUM,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            status=final_status,
            payload=payload_doc,
        )
        row = RjGammaCoreF07State(
            id=deck_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status=final_status,
            version=1,
            payload_json=_canonical_json(payload_doc),
            audit_checksum=checksum,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return (
            self._serialize_deck(
                row,
                deliveries=[],
                latency_ms=(time.perf_counter() - started) * 1000.0,
            ),
            True,
        )

    async def list_decks(self, *, session: AsyncSession, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(RjGammaCoreF07State)
                .where(RjGammaCoreF07State.tenant_id == tenant_id)
                .order_by(RjGammaCoreF07State.created_at.desc())
            )
        ).scalars().all()
        results: list[dict[str, Any]] = []
        for row in rows:
            deliveries = await self._load_deliveries(session=session, tenant_id=tenant_id, deck_id=row.id)
            results.append(self._serialize_deck(row, deliveries=deliveries, latency_ms=0.0))
        return results

    async def get_deck(self, *, session: AsyncSession, tenant_id: str, deck_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_deck_row(session=session, tenant_id=tenant_id, deck_id=deck_id)
        deliveries = await self._load_deliveries(session=session, tenant_id=tenant_id, deck_id=deck_id)
        return self._serialize_deck(
            row,
            deliveries=deliveries,
            latency_ms=(time.perf_counter() - started) * 1000.0,
        )

    async def patch_deck(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        deck_id: str,
        req: WebDeckPatchRequest,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        row = await self._get_deck_row(session=session, tenant_id=tenant_id, deck_id=deck_id)
        if row.version != req.expected_version:
            raise F07DomainError(
                "R30_VERSION_CONFLICT",
                f"Optimistic lock conflict: expected version {req.expected_version}, current is {row.version}.",
                409,
            )

        payload_doc = json.loads(row.payload_json)
        if req.title is not None:
            payload_doc["title"] = req.title
        if req.webhook_url is not None:
            payload_doc["webhook_url"] = req.webhook_url
        if req.require_passcode is not None:
            payload_doc["require_passcode"] = req.require_passcode
        if req.allow_downloads is not None:
            payload_doc["allow_downloads"] = req.allow_downloads
        if req.slides is not None:
            slides_data = [s.model_dump(mode="json") for s in req.slides]
            payload_doc["slides"] = slides_data
            payload_doc["analytics"] = _summarize_analytics(slides_data)

        new_status = req.status.value if req.status is not None else row.status
        new_checksum = compute_hmac_audit_checksum(
            previous_checksum=row.audit_checksum,
            tenant_id=tenant_id,
            idempotency_key=row.idempotency_key,
            status=new_status,
            payload=payload_doc,
        )
        now = datetime.now(UTC).isoformat()
        row.status = new_status
        row.version += 1
        row.payload_json = _canonical_json(payload_doc)
        row.audit_checksum = new_checksum
        row.updated_at = now
        session.add(row)
        await session.commit()
        await session.refresh(row)

        deliveries = await self._load_deliveries(session=session, tenant_id=tenant_id, deck_id=deck_id)
        return self._serialize_deck(
            row,
            deliveries=deliveries,
            latency_ms=(time.perf_counter() - started) * 1000.0,
        )

    async def dispatch_analytics_event(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        deck_id: str,
        delivery_key: str,
        req: WebhookDispatchRequest,
        force_degraded: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """Enqueue and dispatch a CloudEvents 1.0 analytics webhook with zero duplicate side effects."""
        started = time.perf_counter()
        deck_row = await self._get_deck_row(session=session, tenant_id=tenant_id, deck_id=deck_id)
        deck_payload = json.loads(deck_row.payload_json)

        resolved_url = req.target_url or deck_payload.get("webhook_url")
        if not resolved_url:
            raise F07DomainError(
                "R30_MISSING_WEBHOOK_URL",
                "A validated https:// target_url is required to dispatch analytics events.",
                422,
            )
        try:
            resolved_url = validate_ssrf_https_url(resolved_url)
        except ValueError as exc:
            raise F07DomainError("R30_SSRF_BLOCKED", str(exc), 422) from exc

        dispatch_fingerprint_input = {
            "target_url": resolved_url,
            "viewer_session_id": req.viewer_session_id,
            "slide_index": req.slide_index,
            "dwell_ms": req.dwell_ms,
            "interaction_type": req.interaction_type,
            "metadata": req.metadata,
        }
        expected_payload_hash = compute_request_hash(dispatch_fingerprint_input)

        existing = (
            await session.execute(
                select(RjGammaCoreF07Delivery).where(
                    RjGammaCoreF07Delivery.tenant_id == tenant_id,
                    RjGammaCoreF07Delivery.deck_id == deck_id,
                    RjGammaCoreF07Delivery.delivery_key == delivery_key,
                )
            )
        ).scalar_one_or_none()

        if existing is not None:
            existing_doc = json.loads(existing.payload_json)
            if not hmac.compare_digest(existing_doc.get("request_hash", ""), expected_payload_hash):
                raise F07DomainError(
                    "R30_DELIVERY_IDEMPOTENCY_CONFLICT",
                    "delivery_key reused with a conflicting dispatch payload.",
                    409,
                )
            # Zero duplicate side effects: if already DELIVERED or DEAD_LETTERED, replay immediately.
            if existing.status in {DeliveryStatus.DELIVERED.value, DeliveryStatus.DEAD_LETTERED.value}:
                return (
                    self._serialize_delivery(
                        existing,
                        replayed=True,
                        latency_ms=(time.perf_counter() - started) * 1000.0,
                    ),
                    False,
                )
            # Retry an existing pending/retry_scheduled/circuit_open delivery in-place (no duplicate row).
            return (
                await self._execute_delivery_attempt(
                    session=session,
                    deck_row=deck_row,
                    deck_payload=deck_payload,
                    delivery=existing,
                    req=req,
                    force_degraded=force_degraded,
                    started=started,
                ),
                False,
            )

        now_dt = datetime.now(UTC)
        now_iso = now_dt.isoformat()
        delivery_id = f"dlv_{uuid.uuid4().hex[:16]}"
        cloudevent = build_cloudevent(
            event_type=EVENT_TYPE,
            source=f"{EVENT_SOURCE_PREFIX}/{deck_id}",
            subject=f"deck/{deck_id}/slide/{req.slide_index}",
            tenant_id=tenant_id,
            event_id=delivery_id,
            data={
                "deck_id": deck_id,
                "slug": deck_payload.get("slug"),
                "viewer_session_id": req.viewer_session_id,
                "slide_index": req.slide_index,
                "dwell_ms": req.dwell_ms,
                "interaction_type": req.interaction_type,
                "metadata": req.metadata,
                "delivery_key": delivery_key,
            },
        )
        delivery_doc = {
            "request_hash": expected_payload_hash,
            "cloudevent": cloudevent,
            "max_attempts": req.max_attempts,
            "retry_delay_seconds": 0.0,
            "last_error": None,
            "circuit_origin": target_origin_key(tenant_id, resolved_url),
        }
        checksum = compute_hmac_audit_checksum(
            previous_checksum=deck_row.audit_checksum,
            tenant_id=tenant_id,
            idempotency_key=delivery_key,
            status=DeliveryStatus.PENDING.value,
            payload=delivery_doc,
        )
        delivery = RjGammaCoreF07Delivery(
            id=delivery_id,
            deck_id=deck_id,
            tenant_id=tenant_id,
            delivery_key=delivery_key,
            target_url=resolved_url,
            event_type=EVENT_TYPE,
            status=DeliveryStatus.PENDING.value,
            attempt_count=0,
            next_retry_at=None,
            payload_json=_canonical_json(delivery_doc),
            checksum=checksum,
            created_at=now_iso,
        )
        session.add(delivery)
        await session.flush()

        serialized = await self._execute_delivery_attempt(
            session=session,
            deck_row=deck_row,
            deck_payload=deck_payload,
            delivery=delivery,
            req=req,
            force_degraded=force_degraded,
            started=started,
        )
        return serialized, True

    async def _execute_delivery_attempt(
        self,
        *,
        session: AsyncSession,
        deck_row: RjGammaCoreF07State,
        deck_payload: dict[str, Any],
        delivery: RjGammaCoreF07Delivery,
        req: WebhookDispatchRequest,
        force_degraded: bool,
        started: float,
    ) -> dict[str, Any]:
        delivery_doc = json.loads(delivery.payload_json)
        origin_key = target_origin_key(delivery.tenant_id, delivery.target_url)
        now_dt = datetime.now(UTC)

        # Fail-fast if per-target circuit breaker is open.
        if self._circuit_breaker.is_open(origin_key):
            delay = compute_exponential_jitter_backoff_seconds(max(1, delivery.attempt_count + 1))
            delivery.status = DeliveryStatus.CIRCUIT_OPEN.value
            delivery.next_retry_at = (now_dt + timedelta(seconds=delay)).isoformat()
            delivery_doc["retry_delay_seconds"] = delay
            delivery_doc["last_error"] = "Per-target circuit breaker is open."
            delivery_doc["circuit_open"] = True
            delivery.payload_json = _canonical_json(delivery_doc)
            delivery.checksum = compute_hmac_audit_checksum(
                previous_checksum=delivery.checksum,
                tenant_id=delivery.tenant_id,
                idempotency_key=delivery.delivery_key,
                status=delivery.status,
                payload=delivery_doc,
            )
            session.add(delivery)
            await session.commit()
            await session.refresh(delivery)
            return self._serialize_delivery(
                delivery,
                replayed=False,
                latency_ms=(time.perf_counter() - started) * 1000.0,
            )

        # Degraded tenant mode queues delivery durably without calling external target.
        if force_degraded or self.is_tenant_degraded(delivery.tenant_id):
            delivery.attempt_count += 1
            delay = compute_exponential_jitter_backoff_seconds(delivery.attempt_count)
            delivery.status = DeliveryStatus.RETRY_SCHEDULED.value
            delivery.next_retry_at = (now_dt + timedelta(seconds=delay)).isoformat()
            delivery_doc["retry_delay_seconds"] = delay
            delivery_doc["last_error"] = "Tenant degraded fallback: delivery deferred to durable queue."
            delivery_doc["degraded_fallback_used"] = True
            delivery.payload_json = _canonical_json(delivery_doc)
            delivery.checksum = compute_hmac_audit_checksum(
                previous_checksum=delivery.checksum,
                tenant_id=delivery.tenant_id,
                idempotency_key=delivery.delivery_key,
                status=delivery.status,
                payload=delivery_doc,
            )
            session.add(delivery)
            await session.commit()
            await session.refresh(delivery)
            return self._serialize_delivery(
                delivery,
                replayed=False,
                latency_ms=(time.perf_counter() - started) * 1000.0,
            )

        delivery.attempt_count += 1
        sig_header = hmac.new(
            _seal_secret(),
            _canonical_json(delivery_doc["cloudevent"]).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        headers = {
            "Content-Type": "application/cloudevents+json",
            "X-RJ-Gamma-Signature-256": f"sha256={sig_header}",
            "X-RJ-Gamma-Delivery-Key": delivery.delivery_key,
        }

        if req.simulate_failure:
            delivered_ok, err_msg = False, "Simulated downstream webhook 503 failure."
        elif self._transport is not None:
            delivered_ok, err_msg = self._transport(delivery.target_url, delivery_doc["cloudevent"], headers)
        else:
            delivered_ok, err_msg = True, None

        if delivered_ok:
            self._circuit_breaker.record_success(origin_key)
            self._record_side_effect(delivery.id)
            delivery.status = DeliveryStatus.DELIVERED.value
            delivery.next_retry_at = None
            delivery_doc["retry_delay_seconds"] = 0.0
            delivery_doc["last_error"] = None
            delivery_doc["circuit_open"] = False
            delivery_doc["signature_header"] = headers["X-RJ-Gamma-Signature-256"]

            # Update deck aggregate viewer analytics on successful delivery (exactly once).
            self._apply_analytics_increment(deck_payload, req)
            deck_row.payload_json = _canonical_json(deck_payload)
            deck_row.updated_at = now_dt.isoformat()
            deck_row.audit_checksum = compute_hmac_audit_checksum(
                previous_checksum=deck_row.audit_checksum,
                tenant_id=deck_row.tenant_id,
                idempotency_key=deck_row.idempotency_key,
                status=deck_row.status,
                payload=deck_payload,
            )
            session.add(deck_row)
        else:
            circuit_tripped = self._circuit_breaker.record_failure(origin_key)
            max_attempts = int(delivery_doc.get("max_attempts", req.max_attempts))
            delay = compute_exponential_jitter_backoff_seconds(delivery.attempt_count)
            delivery_doc["retry_delay_seconds"] = delay
            delivery_doc["last_error"] = err_msg or "Downstream webhook delivery failed."
            delivery_doc["circuit_open"] = circuit_tripped
            if delivery.attempt_count >= max_attempts:
                delivery.status = DeliveryStatus.DEAD_LETTERED.value
                delivery.next_retry_at = None
            elif circuit_tripped:
                delivery.status = DeliveryStatus.CIRCUIT_OPEN.value
                delivery.next_retry_at = (now_dt + timedelta(seconds=delay)).isoformat()
            else:
                delivery.status = DeliveryStatus.RETRY_SCHEDULED.value
                delivery.next_retry_at = (now_dt + timedelta(seconds=delay)).isoformat()

        delivery.payload_json = _canonical_json(delivery_doc)
        delivery.checksum = compute_hmac_audit_checksum(
            previous_checksum=delivery.checksum,
            tenant_id=delivery.tenant_id,
            idempotency_key=delivery.delivery_key,
            status=delivery.status,
            payload=delivery_doc,
        )
        session.add(delivery)
        await session.commit()
        await session.refresh(delivery)
        return self._serialize_delivery(
            delivery,
            replayed=False,
            latency_ms=(time.perf_counter() - started) * 1000.0,
        )

    @staticmethod
    def _apply_analytics_increment(deck_payload: dict[str, Any], req: WebhookDispatchRequest) -> None:
        slides: list[dict[str, Any]] = deck_payload.setdefault("slides", [])
        target_slide = next((s for s in slides if int(s.get("slide_index", -1)) == req.slide_index), None)
        if target_slide is None:
            target_slide = {
                "slide_index": req.slide_index,
                "slide_title": f"Slide {req.slide_index + 1}",
                "views": 0,
                "unique_viewers": 0,
                "avg_dwell_ms": 0,
                "cta_clicks": 0,
            }
            slides.append(target_slide)

        prev_views = int(target_slide.get("views", 0))
        prev_dwell = int(target_slide.get("avg_dwell_ms", 0))
        if req.interaction_type in {"slide_view", "deck_complete", "share_open"}:
            new_views = prev_views + 1
            target_slide["views"] = new_views
            target_slide["unique_viewers"] = max(int(target_slide.get("unique_viewers", 0)), new_views)
            target_slide["avg_dwell_ms"] = round(((prev_dwell * prev_views) + req.dwell_ms) / new_views)
        elif req.interaction_type == "cta_click":
            target_slide["cta_clicks"] = int(target_slide.get("cta_clicks", 0)) + 1

        deck_payload["analytics"] = _summarize_analytics(slides)

    async def get_stream_events(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        deck_id: str,
    ) -> list[dict[str, Any]]:
        deck_row = await self._get_deck_row(session=session, tenant_id=tenant_id, deck_id=deck_id)
        deck_payload = json.loads(deck_row.payload_json)
        deliveries = await self._load_deliveries(session=session, tenant_id=tenant_id, deck_id=deck_id)

        events: list[dict[str, Any]] = [
            build_cloudevent(
                event_type=EVENT_TYPE,
                source=f"{EVENT_SOURCE_PREFIX}/{deck_id}",
                subject=f"deck/{deck_id}/snapshot",
                tenant_id=tenant_id,
                event_id=f"{deck_id}:v{deck_row.version}",
                data={
                    "schema_version": SCHEMA_VERSION,
                    "deck_id": deck_row.id,
                    "status": deck_row.status,
                    "version": deck_row.version,
                    "audit_checksum": deck_row.audit_checksum,
                    "analytics": deck_payload.get("analytics", {}),
                },
            )
        ]
        for delivery in deliveries:
            delivery_doc = json.loads(delivery.payload_json)
            ce = delivery_doc.get("cloudevent")
            if isinstance(ce, dict):
                events.append(ce)
        return events

    async def delete_deck_cascading(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        deck_id: str,
    ) -> dict[str, Any]:
        row = await self._get_deck_row(session=session, tenant_id=tenant_id, deck_id=deck_id)
        deliv_result = await session.execute(
            delete(RjGammaCoreF07Delivery).where(
                RjGammaCoreF07Delivery.deck_id == deck_id,
                RjGammaCoreF07Delivery.tenant_id == tenant_id,
            )
        )
        purged_deliveries = int(deliv_result.rowcount or 0)
        await session.delete(row)
        await session.commit()
        return {
            "schema_version": SCHEMA_VERSION,
            "deleted": True,
            "deck_id": deck_id,
            "tenant_id": tenant_id,
            "purged_deliveries": purged_deliveries,
        }

    async def _get_deck_row(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        deck_id: str,
    ) -> RjGammaCoreF07State:
        row = (
            await session.execute(
                select(RjGammaCoreF07State).where(
                    RjGammaCoreF07State.id == deck_id,
                    RjGammaCoreF07State.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise F07DomainError("R30_NOT_FOUND", f"Interactive web deck '{deck_id}' not found.", 404)
        return row

    async def _load_deliveries(
        self,
        *,
        session: AsyncSession,
        tenant_id: str,
        deck_id: str,
    ) -> list[RjGammaCoreF07Delivery]:
        return list(
            (
                await session.execute(
                    select(RjGammaCoreF07Delivery)
                    .where(
                        RjGammaCoreF07Delivery.deck_id == deck_id,
                        RjGammaCoreF07Delivery.tenant_id == tenant_id,
                    )
                    .order_by(RjGammaCoreF07Delivery.created_at.asc())
                )
            ).scalars().all()
        )

    def _serialize_deck(
        self,
        row: RjGammaCoreF07State,
        *,
        deliveries: list[RjGammaCoreF07Delivery],
        latency_ms: float,
    ) -> dict[str, Any]:
        payload_doc = json.loads(row.payload_json)
        return {
            "schema_version": SCHEMA_VERSION,
            "feature_id": "R30-F07",
            "deck_id": row.id,
            "resource_id": row.id,
            "tenant_id": row.tenant_id,
            "idempotency_key": row.idempotency_key,
            "request_hash": row.request_hash,
            "status": row.status,
            "version": row.version,
            "audit_checksum": row.audit_checksum,
            "degraded_fallback_used": bool(payload_doc.get("degraded_fallback_used", False)),
            "server_latency_ms": round(latency_ms, 3),
            "title": payload_doc["title"],
            "slug": payload_doc["slug"],
            "presentation_id": payload_doc["presentation_id"],
            "webhook_url": payload_doc.get("webhook_url"),
            "require_passcode": bool(payload_doc.get("require_passcode", False)),
            "allow_downloads": bool(payload_doc.get("allow_downloads", True)),
            "slides": payload_doc.get("slides", []),
            "analytics": payload_doc.get("analytics", _summarize_analytics([])),
            "deliveries": [self._serialize_delivery(d, replayed=False, latency_ms=0.0) for d in deliveries],
            "delivery_count": len(deliveries),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    def _serialize_delivery(
        self,
        delivery: RjGammaCoreF07Delivery,
        *,
        replayed: bool,
        latency_ms: float,
    ) -> dict[str, Any]:
        doc = json.loads(delivery.payload_json)
        origin_key = target_origin_key(delivery.tenant_id, delivery.target_url)
        return {
            "schema_version": SCHEMA_VERSION,
            "delivery_id": delivery.id,
            "deck_id": delivery.deck_id,
            "tenant_id": delivery.tenant_id,
            "delivery_key": delivery.delivery_key,
            "target_url": delivery.target_url,
            "event_type": delivery.event_type,
            "status": delivery.status,
            "attempt_count": delivery.attempt_count,
            "next_retry_at": delivery.next_retry_at,
            "retry_delay_seconds": float(doc.get("retry_delay_seconds", 0.0)),
            "circuit_open": self._circuit_breaker.is_open(origin_key),
            "circuit_failure_count": self._circuit_breaker.failure_count(origin_key),
            "side_effects_executed": self.get_side_effect_count(delivery.id),
            "replayed": replayed,
            "last_error": doc.get("last_error"),
            "cloudevent": doc.get("cloudevent"),
            "checksum": delivery.checksum,
            "server_latency_ms": round(latency_ms, 3),
            "created_at": delivery.created_at,
        }


async def ensure_f07_tables(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
