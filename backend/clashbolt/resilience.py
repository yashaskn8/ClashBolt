"""Gap C: Circuit breaker and retry with exponential backoff.

In-process circuit breaker to prevent cascade failures when external
dependencies (database, target service) become unavailable. No external
dependencies — pure Python threading primitives.

States:
    CLOSED    -> normal operation, failures increment counter
    OPEN      -> all calls fail-fast, timer runs toward recovery
    HALF_OPEN -> one probe call allowed at a time; success resets, failure reopens
"""

import functools
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import TypeVar

_T = TypeVar("_T")

_SECRET_PATTERNS = (
    re.compile(r"(postgresql|postgres|http|https)://[^\s\"']+", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"(password|secret|token|apikey|api_key)\s*=\s*[^\s,;]+", re.IGNORECASE),
)
_MAX_DEAD_LETTER_ERROR_LEN = 500
_MAX_DEAD_LETTER_CTX_KEYS = 32
_MAX_DEAD_LETTER_CTX_VAL_LEN = 256


def _scrub_text(value: str, *, max_len: int) -> str:
    cleaned = value
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..."
    return cleaned


def _scrub_context(context: dict | None) -> dict:
    if not isinstance(context, dict):
        return {}
    sanitized: dict[str, object] = {}
    for idx, (raw_k, raw_v) in enumerate(context.items()):
        if idx >= _MAX_DEAD_LETTER_CTX_KEYS:
            break
        key = _scrub_text(str(raw_k), max_len=64)
        if any(tok in key.lower() for tok in ("secret", "password", "token", "dsn", "key")):
            sanitized[key] = "[REDACTED]"
        elif isinstance(raw_v, (int, float, bool)) or raw_v is None:
            sanitized[key] = raw_v
        else:
            sanitized[key] = _scrub_text(str(raw_v), max_len=_MAX_DEAD_LETTER_CTX_VAL_LEN)
    return sanitized


class CircuitBreaker:
    """Thread-safe circuit breaker for protecting external dependency calls.

    Args:
        failure_threshold: Consecutive failures before opening the circuit.
        recovery_timeout: Seconds to wait in OPEN before trying HALF_OPEN.
        name: Human-readable name for logging and metrics.
    """

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        name: str = "default",
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if recovery_timeout <= 0:
            raise ValueError("recovery_timeout must be > 0")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be a non-empty string")
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self.name = name.strip()
        self._lock = threading.Lock()
        self._state = self.CLOSED
        self._failure_count = 0
        self._last_failure_time: float = 0.0
        self._success_count = 0
        self._total_trips = 0
        self._half_open_in_flight = False
        self._half_open_started_at: float = 0.0

    @property
    def state(self) -> str:
        with self._lock:
            return self._evaluate_state()

    @property
    def failure_count(self) -> int:
        with self._lock:
            return self._failure_count

    @property
    def total_trips(self) -> int:
        with self._lock:
            return self._total_trips

    def _evaluate_state(self) -> str:
        """Must be called under _lock."""
        if self._state == self.OPEN:
            elapsed = time.monotonic() - self._last_failure_time
            if elapsed >= self._recovery_timeout:
                self._state = self.HALF_OPEN
                self._half_open_in_flight = False
        return self._state

    def allow_request(self) -> bool:
        """Check if a request should be allowed through (single-probe in HALF_OPEN)."""
        with self._lock:
            state = self._evaluate_state()
            if state == self.OPEN:
                return False
            if state == self.HALF_OPEN:
                now = time.monotonic()
                if (
                    self._half_open_in_flight
                    and (now - self._half_open_started_at) < self._recovery_timeout
                ):
                    return False
                self._half_open_in_flight = True
                self._half_open_started_at = now
                return True
            return True

    def record_success(self) -> None:
        """Record a successful call — reset circuit to CLOSED."""
        with self._lock:
            self._failure_count = 0
            self._success_count += 1
            self._state = self.CLOSED
            self._half_open_in_flight = False

    def record_failure(self) -> None:
        """Record a failed call — increment toward threshold."""
        with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.monotonic()
            if self._state == self.HALF_OPEN:
                # Probe failed — reopen immediately.
                self._state = self.OPEN
                self._half_open_in_flight = False
                self._total_trips += 1
            elif self._failure_count >= self._failure_threshold:
                if self._state != self.OPEN:
                    self._total_trips += 1
                self._state = self.OPEN
                self._half_open_in_flight = False

    def reset(self) -> None:
        """Manually reset the circuit to CLOSED."""
        with self._lock:
            self._state = self.CLOSED
            self._failure_count = 0
            self._half_open_in_flight = False

    def call(self, func: Callable[..., _T], *args, **kwargs) -> _T:
        """Execute ``func`` under circuit breaker protection."""
        if not self.allow_request():
            raise CircuitOpenError(self.name)
        try:
            result = func(*args, **kwargs)
        except Exception:
            self.record_failure()
            raise
        self.record_success()
        return result

    def status(self) -> dict:
        """Return current circuit breaker status for diagnostics."""
        with self._lock:
            state = self._evaluate_state()
            return {
                "name": self.name,
                "state": state,
                "failure_count": self._failure_count,
                "failure_threshold": self._failure_threshold,
                "recovery_timeout": self._recovery_timeout,
                "total_trips": self._total_trips,
                "success_count": self._success_count,
                "half_open_probe_in_flight": self._half_open_in_flight,
            }


class CircuitOpenError(Exception):
    """Raised when a call is rejected because the circuit is OPEN."""

    def __init__(self, breaker_name: str) -> None:
        super().__init__(f"Circuit breaker '{breaker_name}' is OPEN")
        self.breaker_name = breaker_name


def retry_with_backoff(
    max_retries: int = 3,
    base_delay: float = 0.1,
    max_delay: float = 5.0,
    retryable_exceptions: tuple[type[BaseException], ...] = (Exception,),
):
    """Decorator: retry a function with exponential backoff and jitter.

    Args:
        max_retries: Maximum retry attempts (0 = no retries).
        base_delay: Initial delay in seconds.
        max_delay: Maximum delay cap in seconds.
        retryable_exceptions: Exception types that trigger a retry.
    """
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")
    if base_delay < 0 or max_delay < 0:
        raise ValueError("delays must be >= 0")

    def decorator(func: Callable[..., _T]) -> Callable[..., _T]:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> _T:
            last_error: BaseException | None = None
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except retryable_exceptions as exc:
                    last_error = exc
                    if attempt == max_retries:
                        raise
                    delay = min(base_delay * (2 ** attempt), max_delay)
                    # Add jitter: 50-100% of computed delay (non-cryptographic timing jitter).
                    jittered = delay * (0.5 + random.random() * 0.5)  # nosec B311
                    time.sleep(jittered)
            assert last_error is not None  # pragma: no cover
            raise last_error  # pragma: no cover

        return wrapper

    return decorator


# Global circuit breakers for ClashBolt's external dependencies.
_BREAKERS_LOCK = threading.Lock()
_BREAKERS: dict[str, CircuitBreaker] = {}


def get_breaker(
    name: str,
    failure_threshold: int = 5,
    recovery_timeout: float = 30.0,
) -> CircuitBreaker:
    """Get or create a named circuit breaker (singleton per name)."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("breaker name must be a non-empty string")
    key = name.strip()
    with _BREAKERS_LOCK:
        if key not in _BREAKERS:
            _BREAKERS[key] = CircuitBreaker(
                failure_threshold=failure_threshold,
                recovery_timeout=recovery_timeout,
                name=key,
            )
        return _BREAKERS[key]


def all_breaker_statuses() -> list[dict]:
    """Return status of all registered circuit breakers."""
    with _BREAKERS_LOCK:
        breakers = list(_BREAKERS.values())
    return [b.status() for b in breakers]


# Dead letter log — bounded in-process queue for failed operations.
_DEAD_LETTER_LOCK = threading.Lock()
_DEAD_LETTERS: deque[dict] = deque(maxlen=500)


def record_dead_letter(
    operation: str,
    error: str,
    context: dict | None = None,
    *,
    project_id: str | None = None,
) -> None:
    """Record a failed operation with secret scrubbing and length bounds."""
    entry = {
        "timestamp": time.time(),
        "operation": _scrub_text(str(operation), max_len=128),
        "error": _scrub_text(str(error), max_len=_MAX_DEAD_LETTER_ERROR_LEN),
        "context": _scrub_context(context),
        "project_id": project_id,
    }
    with _DEAD_LETTER_LOCK:
        _DEAD_LETTERS.append(entry)


def dead_letter_snapshot(*, project_id: str | None = None) -> list[dict]:
    """Return a copy of the dead letter log (optionally filtered by project_id)."""
    with _DEAD_LETTER_LOCK:
        return [
            {**entry, "context": dict(entry.get("context", {}))}
            for entry in _DEAD_LETTERS
            if project_id is None or entry.get("project_id") == project_id
        ]
