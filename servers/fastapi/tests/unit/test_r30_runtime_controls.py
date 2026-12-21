from datetime import datetime

import pytest

from core.r30_batch1 import r30_runtime_controls as controls


def test_limiter_refills_and_keeps_tenants_separate(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(controls.time, "monotonic", lambda: clock[0])
    limiter = controls.TenantTokenBucketLimiter(capacity=2, refill_per_second=0.5)
    assert limiter.check_and_consume("a", 2).remaining == 0
    denied = limiter.check_and_consume("a")
    assert not denied.allowed and denied.retry_after_seconds == 2
    assert limiter.check_and_consume("b").remaining == 1
    clock[0] += 2
    assert limiter.check_and_consume("a").allowed
    assert not limiter.check_and_consume("a").allowed
    limiter.reset("a")
    assert limiter.check_and_consume("a", 2).allowed


@pytest.mark.parametrize("cost", [0.0, -1.0, float("nan"), float("inf")])
def test_limiter_rejects_invalid_costs_without_changing_budget(cost):
    limiter = controls.TenantTokenBucketLimiter(capacity=2)
    with pytest.raises(ValueError, match="cost"):
        limiter.check_and_consume("a", cost)
    assert limiter.check_and_consume("a", 2).allowed


def test_limiter_retry_after_uses_configured_fractional_rate():
    limiter = controls.TenantTokenBucketLimiter(capacity=1, refill_per_second=0.005)
    assert limiter.check_and_consume("a").allowed
    assert limiter.check_and_consume("a").retry_after_seconds == 200


def test_circuit_breaker_isolates_tenants_and_expires_old_failures():
    breaker = controls.TenantSlidingWindowCircuitBreaker(failure_threshold=2, window_seconds=10)
    assert not breaker.record_failure("a", now=1)
    assert breaker.record_failure("a", now=3)
    assert breaker.is_open("a", now=3)
    assert not breaker.is_open("other", now=3)
    assert breaker.failure_count("a", now=12) == 1
    assert not breaker.is_open("a", now=12)
    breaker.record_success("a")
    assert breaker.failure_count("a", now=12) == 0


def test_signing_secret_fails_closed_when_required(monkeypatch):
    monkeypatch.delenv("TEST_SHARED_SIGNING_SECRET", raising=False)
    monkeypatch.setenv("RJ_GAMMA_REQUIRE_SECRET", "true")
    with pytest.raises(controls.SecretConfigurationError, match="required"):
        controls.get_validated_signing_secret("TEST_SHARED_SIGNING_SECRET")


def test_cloud_event_contains_tenant_and_supplied_event_id():
    event = controls.build_cloudevent(
        event_type="example.deck.ready", source="/decks", subject="deck-1",
        tenant_id="tenant-a", data={"status": "ready"}, event_id="event-1",
    )
    assert event["specversion"] == "1.0"
    assert event["id"] == "event-1"
    assert event["tenantid"] == "tenant-a"
    assert event["data"] == {"status": "ready"}
    assert datetime.fromisoformat(event["time"]).utcoffset().total_seconds() == 0
