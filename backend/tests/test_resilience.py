"""Tests for clashbolt.resilience — circuit breaker, retry, and dead letter log."""

import threading
import time

import pytest
from clashbolt.resilience import (
    _BREAKERS,
    _BREAKERS_LOCK,
    _DEAD_LETTER_LOCK,
    _DEAD_LETTERS,
    CircuitBreaker,
    CircuitOpenError,
    all_breaker_statuses,
    dead_letter_snapshot,
    get_breaker,
    record_dead_letter,
    retry_with_backoff,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _isolate_globals():
    """Clear global state before each test."""
    with _BREAKERS_LOCK:
        _BREAKERS.clear()
    with _DEAD_LETTER_LOCK:
        _DEAD_LETTERS.clear()
    yield


# ---------------------------------------------------------------------------
# CircuitBreaker unit tests
# ---------------------------------------------------------------------------
class TestCircuitBreaker:
    def test_initial_state_is_closed(self):
        cb = CircuitBreaker(failure_threshold=3, recovery_timeout=5.0, name="test")
        assert cb.state == CircuitBreaker.CLOSED
        assert cb.failure_count == 0
        assert cb.total_trips == 0

    def test_stays_closed_below_threshold(self):
        cb = CircuitBreaker(failure_threshold=3, recovery_timeout=5.0, name="test")
        cb.record_failure()
        cb.record_failure()
        assert cb.state == CircuitBreaker.CLOSED
        assert cb.failure_count == 2
        assert cb.allow_request() is True

    def test_opens_at_threshold(self):
        cb = CircuitBreaker(failure_threshold=3, recovery_timeout=5.0, name="test")
        for _ in range(3):
            cb.record_failure()
        assert cb.state == CircuitBreaker.OPEN
        assert cb.total_trips == 1
        assert cb.allow_request() is False

    def test_success_resets_to_closed(self):
        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=5.0, name="test")
        cb.record_failure()
        cb.record_success()
        assert cb.state == CircuitBreaker.CLOSED
        assert cb.failure_count == 0

    def test_transitions_to_half_open_after_timeout(self):
        cb = CircuitBreaker(failure_threshold=1, recovery_timeout=0.02, name="test")
        cb.record_failure()
        assert cb.state == CircuitBreaker.OPEN
        time.sleep(0.08)
        assert cb.state == CircuitBreaker.HALF_OPEN
        assert cb.allow_request() is True

    def test_half_open_failure_reopens(self):
        cb = CircuitBreaker(failure_threshold=1, recovery_timeout=0.02, name="test")
        cb.record_failure()
        time.sleep(0.08)
        assert cb.state == CircuitBreaker.HALF_OPEN
        cb.record_failure()  # Probe failed.
        assert cb.state == CircuitBreaker.OPEN
        assert cb.total_trips == 2

    def test_half_open_success_closes(self):
        cb = CircuitBreaker(failure_threshold=1, recovery_timeout=0.02, name="test")
        cb.record_failure()
        time.sleep(0.08)
        cb.record_success()
        assert cb.state == CircuitBreaker.CLOSED

    def test_manual_reset(self):
        cb = CircuitBreaker(failure_threshold=1, recovery_timeout=5.0, name="test")
        cb.record_failure()
        assert cb.state == CircuitBreaker.OPEN
        cb.reset()
        assert cb.state == CircuitBreaker.CLOSED
        assert cb.failure_count == 0

    def test_status_dict(self):
        cb = CircuitBreaker(failure_threshold=5, recovery_timeout=30.0, name="db")
        status = cb.status()
        assert status["name"] == "db"
        assert status["state"] == "CLOSED"
        assert status["failure_threshold"] == 5
        assert status["recovery_timeout"] == 30.0

    def test_invalid_threshold_raises(self):
        with pytest.raises(ValueError, match="failure_threshold"):
            CircuitBreaker(failure_threshold=0)

    def test_invalid_timeout_raises(self):
        with pytest.raises(ValueError, match="recovery_timeout"):
            CircuitBreaker(recovery_timeout=-1)

    def test_thread_safety(self):
        """Hammer the circuit breaker from multiple threads."""
        cb = CircuitBreaker(failure_threshold=50, recovery_timeout=1.0, name="mt")
        errors: list[Exception] = []

        def worker():
            try:
                for _ in range(100):
                    cb.record_failure()
                    cb.allow_request()
                    _ = cb.state
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors


# ---------------------------------------------------------------------------
# CircuitOpenError
# ---------------------------------------------------------------------------
class TestCircuitOpenError:
    def test_message(self):
        err = CircuitOpenError("database")
        assert "database" in str(err)
        assert err.breaker_name == "database"


# ---------------------------------------------------------------------------
# retry_with_backoff
# ---------------------------------------------------------------------------
class TestRetryWithBackoff:
    def test_succeeds_without_retry(self):
        call_count = 0

        @retry_with_backoff(max_retries=3, base_delay=0.001)
        def succeed():
            nonlocal call_count
            call_count += 1
            return "ok"

        assert succeed() == "ok"
        assert call_count == 1

    def test_retries_on_failure_then_succeeds(self):
        call_count = 0

        @retry_with_backoff(max_retries=3, base_delay=0.001, max_delay=0.01)
        def flaky():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ValueError("transient")
            return "recovered"

        assert flaky() == "recovered"
        assert call_count == 3

    def test_raises_after_exhausting_retries(self):
        @retry_with_backoff(max_retries=2, base_delay=0.001, max_delay=0.01)
        def always_fail():
            raise RuntimeError("permanent")

        with pytest.raises(RuntimeError, match="permanent"):
            always_fail()

    def test_only_retries_specified_exceptions(self):
        call_count = 0

        @retry_with_backoff(
            max_retries=3,
            base_delay=0.001,
            retryable_exceptions=(ValueError,),
        )
        def wrong_error():
            nonlocal call_count
            call_count += 1
            raise TypeError("not retryable")

        with pytest.raises(TypeError):
            wrong_error()
        assert call_count == 1  # No retries for TypeError.


# ---------------------------------------------------------------------------
# Global breaker registry
# ---------------------------------------------------------------------------
class TestBreakerRegistry:
    def test_get_breaker_singleton(self):
        b1 = get_breaker("db")
        b2 = get_breaker("db")
        assert b1 is b2

    def test_get_breaker_distinct_names(self):
        b1 = get_breaker("db")
        b2 = get_breaker("target")
        assert b1 is not b2

    def test_all_breaker_statuses(self):
        get_breaker("alpha")
        get_breaker("beta")
        statuses = all_breaker_statuses()
        names = {s["name"] for s in statuses}
        assert names == {"alpha", "beta"}


# ---------------------------------------------------------------------------
# Dead letter log
# ---------------------------------------------------------------------------
class TestDeadLetterLog:
    def test_record_and_snapshot(self):
        record_dead_letter("backup", "timeout", {"plan_id": "abc"})
        snap = dead_letter_snapshot()
        assert len(snap) == 1
        assert snap[0]["operation"] == "backup"
        assert snap[0]["error"] == "timeout"
        assert snap[0]["context"]["plan_id"] == "abc"
        assert "timestamp" in snap[0]

    def test_snapshot_is_copy(self):
        record_dead_letter("op", "err")
        snap1 = dead_letter_snapshot()
        snap1.clear()
        assert len(dead_letter_snapshot()) == 1

    def test_bounded_capacity(self):
        for i in range(510):
            record_dead_letter(f"op-{i}", "err")
        snap = dead_letter_snapshot()
        assert len(snap) == 500  # maxlen enforced

    def test_empty_context_default(self):
        record_dead_letter("op", "err")
        snap = dead_letter_snapshot()
        assert snap[0]["context"] == {}

    def test_dead_letter_scrubs_secrets_and_caps_size(self):
        record_dead_letter(
            "db_op",
            "failed connecting to postgresql://user:supersecret@127.0.0.1:5432/db",
            {"api_token": "tok-123", "note": "Bearer secret-abc " + "x" * 400},
        )
        snap = dead_letter_snapshot()
        assert "supersecret" not in snap[0]["error"]
        assert "[REDACTED]" in snap[0]["error"]
        assert snap[0]["context"]["api_token"] == "[REDACTED]"
        assert "secret-abc" not in str(snap[0]["context"]["note"])
        assert len(str(snap[0]["context"]["note"])) <= 256


class TestResilienceHardening:
    def test_half_open_allows_only_single_probe(self):
        cb = CircuitBreaker(failure_threshold=1, recovery_timeout=0.02, name="probe")
        cb.record_failure()
        assert cb.state == CircuitBreaker.OPEN
        time.sleep(0.08)
        assert cb.allow_request() is True
        # Concurrent second caller must be rejected while first probe is in flight.
        assert cb.allow_request() is False
        cb.record_success()
        assert cb.allow_request() is True

    def test_call_helper_records_success_and_failure(self):
        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=5.0, name="helper")
        assert cb.call(lambda x: x + 1, 2) == 3
        with pytest.raises(RuntimeError):
            cb.call(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        assert cb.failure_count == 1
        with pytest.raises(RuntimeError):
            cb.call(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        assert cb.state == CircuitBreaker.OPEN
        with pytest.raises(CircuitOpenError):
            cb.call(lambda: "unreachable")
