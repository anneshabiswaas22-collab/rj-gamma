"""Shared production runtime controls for R30 Batch 1 (R30-F01..R30-F05).

Provides:
- Validated environment signing secret loader (zero hardcoded literal secrets).
- Per-tenant adaptive token-bucket rate limiter (429 Too Many Requests).
- Per-tenant sliding-window circuit breaker (5 failures / 30s window).
- CloudEvents 1.0 structured event envelope builder.
"""

from __future__ import annotations

import math
import os
import secrets
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

_SECRET_LOCK = threading.Lock()
_PROCESS_EPHEMERAL_SECRET: bytes | None = None


class SecretConfigurationError(RuntimeError):
    """Raised when a required signing secret is missing in production mode."""


def get_validated_signing_secret(*env_vars: str) -> bytes:
    """Resolve signing secret from environment with fail-closed production semantics.

    Never returns a hardcoded literal fallback string. In production
    (`RJ_GAMMA_ENV=production` or `ENV=production` or `RJ_GAMMA_REQUIRE_SECRET=true`),
    missing environment secrets raise SecretConfigurationError. In local/test runs
    without an explicit env var, generates a process-scoped 256-bit CSPRNG secret.
    """
    candidates = env_vars or (
        "RJ_GAMMA_SIGNING_SECRET",
        "RJ_GAMMA_AUTH_SECRET",
        "AUTH_SECRET_KEY",
    )
    for var in candidates:
        raw = (os.getenv(var) or "").strip()
        if raw:
            if len(raw) < 16:
                raise SecretConfigurationError(
                    f"Environment variable {var} must be at least 16 characters."
                )
            return raw.encode()

    env_mode = (os.getenv("RJ_GAMMA_ENV") or os.getenv("ENV") or "").strip().lower()
    require_secret = (os.getenv("RJ_GAMMA_REQUIRE_SECRET") or "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    if env_mode in {"prod", "production"} or require_secret:
        raise SecretConfigurationError(
            "Signing secret environment variable is required in production "
            f"(checked: {', '.join(candidates)})."
        )

    global _PROCESS_EPHEMERAL_SECRET
    with _SECRET_LOCK:
        if _PROCESS_EPHEMERAL_SECRET is None:
            _PROCESS_EPHEMERAL_SECRET = secrets.token_bytes(32)
        return _PROCESS_EPHEMERAL_SECRET


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after_seconds: int


class TenantTokenBucketLimiter:
    """Per-tenant adaptive token-bucket rate limiter (strict tenant isolation)."""

    def __init__(self, capacity: int = 120, refill_per_second: float = 2.0) -> None:
        if capacity <= 0 or not math.isfinite(refill_per_second) or refill_per_second <= 0:
            raise ValueError("Capacity and refill rate must be positive and finite.")
        self.capacity = capacity
        self.refill_per_second = refill_per_second
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def check_and_consume(self, tenant_id: str, cost: float = 1.0) -> RateLimitDecision:
        if not math.isfinite(cost) or cost <= 0:
            raise ValueError("Rate-limit cost must be positive and finite.")
        with self._lock:
            now = time.monotonic()
            tokens, last = self._buckets.get(tenant_id, (float(self.capacity), now))
            elapsed = max(0.0, now - last)
            tokens = min(float(self.capacity), tokens + elapsed * self.refill_per_second)
            if tokens < cost:
                deficit = cost - tokens
                retry_after = max(1, math.ceil(deficit / self.refill_per_second))
                self._buckets[tenant_id] = (tokens, now)
                return RateLimitDecision(
                    allowed=False,
                    remaining=0,
                    retry_after_seconds=retry_after,
                )
            tokens -= cost
            self._buckets[tenant_id] = (tokens, now)
            return RateLimitDecision(
                allowed=True,
                remaining=int(tokens),
                retry_after_seconds=0,
            )

    def reset(self, tenant_id: str | None = None) -> None:
        with self._lock:
            if tenant_id is None:
                self._buckets.clear()
            else:
                self._buckets.pop(tenant_id, None)


class TenantSlidingWindowCircuitBreaker:
    """Per-tenant sliding-window circuit breaker (default: 5 failures / 30s)."""

    def __init__(self, failure_threshold: int = 5, window_seconds: float = 30.0) -> None:
        if failure_threshold <= 0 or not math.isfinite(window_seconds) or window_seconds <= 0:
            raise ValueError("Failure threshold and window must be positive and finite.")
        self.failure_threshold = failure_threshold
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, tenant_id: str, now: float) -> deque[float]:
        q = self._failures.get(tenant_id, deque())
        cutoff = now - self.window_seconds
        while q and q[0] < cutoff:
            q.popleft()
        if not q:
            self._failures.pop(tenant_id, None)
        return q

    def record_failure(self, tenant_id: str, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
            q = self._prune(tenant_id, ts)
            q.append(ts)
            self._failures[tenant_id] = q
            return len(q) >= self.failure_threshold

    def record_success(self, tenant_id: str) -> None:
        with self._lock:
            self._failures.pop(tenant_id, None)

    def is_open(self, tenant_id: str, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
            q = self._prune(tenant_id, ts)
            return len(q) >= self.failure_threshold

    def failure_count(self, tenant_id: str, now: float | None = None) -> int:
        ts = time.monotonic() if now is None else now
        with self._lock:
            return len(self._prune(tenant_id, ts))

    def reset(self, tenant_id: str | None = None) -> None:
        with self._lock:
            if tenant_id is None:
                self._failures.clear()
            else:
                self._failures.pop(tenant_id, None)


def build_cloudevent(
    *,
    event_type: str,
    source: str,
    subject: str,
    tenant_id: str,
    data: dict[str, Any],
    event_id: str | None = None,
) -> dict[str, Any]:
    """Build a CloudEvents 1.0 compliant structured JSON envelope."""
    return {
        "specversion": "1.0",
        "id": event_id or f"evt_{uuid.uuid4().hex}",
        "source": source,
        "type": event_type,
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "subject": subject,
        "tenantid": tenant_id,
        "data": data,
    }


BATCH1_RATE_LIMITER = TenantTokenBucketLimiter(capacity=120, refill_per_second=2.0)
BATCH1_CIRCUIT_BREAKER = TenantSlidingWindowCircuitBreaker(
    failure_threshold=5,
    window_seconds=30.0,
)
