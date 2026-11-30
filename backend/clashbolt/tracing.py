"""Gap D: OpenTelemetry-compatible distributed tracing (in-process).

Lightweight span tracking compatible with W3C Trace Context headers without
requiring external tracing infrastructure. Spans are stored in-process
with bounded attributes and secret scrubbing, and exposed via diagnostics.

No external dependencies — pure Python threading primitives.
"""

import re
import secrets
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Generator

_HEX_TRACE_RE = re.compile(r"^[0-9a-f]{32}$")
_HEX_SPAN_RE = re.compile(r"^[0-9a-f]{16}$")
_ZERO_TRACE = "0" * 32
_ZERO_SPAN = "0" * 16
_SECRET_PATTERNS = (
    re.compile(r"(postgresql|postgres|http|https)://[^\s\"']+", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"(password|secret|token|apikey|api_key)\s*=\s*[^\s,;]+", re.IGNORECASE),
)
_MAX_SPAN_ATTRIBUTES = 64
_MAX_ATTR_VALUE_LEN = 512


def _scrub_attr_str(value: str) -> str:
    cleaned = value
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    if len(cleaned) > _MAX_ATTR_VALUE_LEN:
        return cleaned[: _MAX_ATTR_VALUE_LEN - 3] + "..."
    return cleaned


def _generate_trace_id() -> str:
    """Generate a 32-hex-char trace ID (W3C Trace Context format)."""
    return secrets.token_hex(16)


def _generate_span_id() -> str:
    """Generate a 16-hex-char span ID (W3C Trace Context format)."""
    return secrets.token_hex(8)


class Span:
    """A single tracing span representing one unit of work."""

    __slots__ = (
        "trace_id",
        "span_id",
        "parent_span_id",
        "name",
        "start_time",
        "end_time",
        "attributes",
        "status",
        "project_id",
    )

    def __init__(
        self,
        name: str,
        trace_id: str,
        span_id: str | None = None,
        parent_span_id: str | None = None,
    ) -> None:
        normalized_trace = trace_id.lower()
        if not _HEX_TRACE_RE.fullmatch(normalized_trace) or normalized_trace == _ZERO_TRACE:
            raise ValueError("trace_id must be a non-zero 32-character hex string")
        resolved_span = (span_id or _generate_span_id()).lower()
        if not _HEX_SPAN_RE.fullmatch(resolved_span) or resolved_span == _ZERO_SPAN:
            raise ValueError("span_id must be a non-zero 16-character hex string")
        resolved_parent: str | None = None
        if parent_span_id is not None:
            candidate = parent_span_id.lower()
            if not _HEX_SPAN_RE.fullmatch(candidate) or candidate == _ZERO_SPAN:
                raise ValueError("parent_span_id must be a non-zero 16-character hex string")
            resolved_parent = candidate

        self.trace_id = normalized_trace
        self.span_id = resolved_span
        self.parent_span_id = resolved_parent
        self.name = str(name)[:128]
        self.start_time = time.time()
        self.end_time: float | None = None
        self.attributes: dict[str, str | int | float | bool] = {}
        self.status = "OK"
        self.project_id: str | None = None

    def set_attribute(self, key: str, value: str | int | float | bool) -> None:
        """Set a bounded, secret-scrubbed span attribute."""
        if len(self.attributes) >= _MAX_SPAN_ATTRIBUTES and key not in self.attributes:
            return
        safe_key = str(key)[:128]
        if isinstance(value, bool):
            self.attributes[safe_key] = value
        elif isinstance(value, (int, float)):
            self.attributes[safe_key] = value
        else:
            self.attributes[safe_key] = _scrub_attr_str(str(value))

    def set_error(self, error: str) -> None:
        """Mark span as errored with scrubbed error text."""
        self.status = "ERROR"
        self.attributes["error.message"] = _scrub_attr_str(str(error))

    def finish(self) -> None:
        """Mark span as complete."""
        self.end_time = time.time()

    @property
    def duration_ms(self) -> float | None:
        if self.end_time is None:
            return None
        return (self.end_time - self.start_time) * 1000.0

    def to_dict(self) -> dict:
        """Serialize span for API exposure."""
        result: dict = {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "name": self.name,
            "start_time": self.start_time,
            "status": self.status,
        }
        if self.parent_span_id:
            result["parent_span_id"] = self.parent_span_id
        if self.end_time is not None and self.duration_ms is not None:
            result["end_time"] = self.end_time
            result["duration_ms"] = round(self.duration_ms, 3)
        if self.attributes:
            result["attributes"] = dict(self.attributes)
        return result


# ---------------------------------------------------------------------------
# W3C Trace Context header parsing
# ---------------------------------------------------------------------------
def parse_traceparent(header: str | None) -> tuple[str, str | None] | None:
    """Parse a W3C traceparent header -> (trace_id, parent_span_id).

    Enforces W3C Trace Context rules:
      - 4 dash-separated fields: version-trace_id-parent_id-trace_flags
      - version must be 2 hex chars and != 'ff'
      - trace_id must be 32 lowercase hex chars and not all-zeros
      - parent_id must be 16 lowercase hex chars and not all-zeros
      - trace_flags must be 2 hex chars
    """
    if not header or len(header) > 128:
        return None
    parts = header.strip().split("-")
    if len(parts) != 4:
        return None
    version, trace_id, parent_id, flags = (p.lower() for p in parts)
    if len(version) != 2 or version == "ff" or not all(c in "0123456789abcdef" for c in version):
        return None
    if len(flags) != 2 or not all(c in "0123456789abcdef" for c in flags):
        return None
    if not _HEX_TRACE_RE.fullmatch(trace_id) or trace_id == _ZERO_TRACE:
        return None
    if not _HEX_SPAN_RE.fullmatch(parent_id) or parent_id == _ZERO_SPAN:
        return None
    return trace_id, parent_id


def format_traceparent(trace_id: str, span_id: str) -> str:
    """Format a W3C traceparent header value."""
    return f"00-{trace_id.lower()}-{span_id.lower()}-01"


# ---------------------------------------------------------------------------
# Global span storage (bounded, in-process)
# ---------------------------------------------------------------------------
_TRACE_LOCK = threading.Lock()
_RECENT_SPANS: deque[Span] = deque(maxlen=2000)


def _store_span(span: Span) -> None:
    """Store a completed span for later retrieval."""
    with _TRACE_LOCK:
        _RECENT_SPANS.append(span)


# Thread-local for current span context.
_THREAD_LOCAL = threading.local()


def _get_span_stack() -> list[Span]:
    stack = getattr(_THREAD_LOCAL, "span_stack", None)
    if stack is None:
        stack = []
        _THREAD_LOCAL.span_stack = stack
    return stack


@contextmanager
def trace_span(
    name: str,
    trace_id: str | None = None,
    parent_span_id: str | None = None,
) -> Generator[Span, None, None]:
    """Context manager that creates and auto-finishes a tracing span.

    If called within an existing span, automatically parents to it.
    """
    stack = _get_span_stack()
    if not trace_id:
        trace_id = stack[-1].trace_id if stack else _generate_trace_id()
    if not parent_span_id and stack:
        parent_span_id = stack[-1].span_id

    span = Span(
        name=name,
        trace_id=trace_id,
        parent_span_id=parent_span_id,
    )
    stack.append(span)
    try:
        yield span
    except Exception as exc:
        span.set_error(type(exc).__name__)
        raise
    finally:
        span.finish()
        _store_span(span)
        if stack and stack[-1] is span:
            stack.pop()


# ---------------------------------------------------------------------------
# Query API
# ---------------------------------------------------------------------------
def get_trace(trace_id: str, *, project_id: str | None = None) -> list[dict]:
    """Retrieve all stored spans for a given trace ID.

    When *project_id* is supplied (accounts mode), only spans tagged with
    that project are returned to prevent cross-tenant information disclosure.
    """
    normalized = trace_id.lower()
    if not _HEX_TRACE_RE.fullmatch(normalized):
        return []
    with _TRACE_LOCK:
        return [
            s.to_dict() for s in _RECENT_SPANS
            if s.trace_id == normalized
            and (project_id is None or getattr(s, "project_id", None) == project_id)
        ]


def recent_traces(limit: int = 50, *, project_id: str | None = None) -> list[dict]:
    """Return summary of recent traces (one entry per unique trace_id).

    When *project_id* is supplied (accounts mode), only spans tagged with
    that project are included to prevent cross-tenant information disclosure.
    """
    bounded_limit = max(1, min(int(limit), 200))
    with _TRACE_LOCK:
        seen: dict[str, dict] = {}
        for span in reversed(_RECENT_SPANS):
            if project_id is not None and getattr(span, "project_id", None) != project_id:
                continue
            if span.trace_id not in seen:
                seen[span.trace_id] = {
                    "trace_id": span.trace_id,
                    "root_span": span.name,
                    "start_time": span.start_time,
                    "status": span.status,
                }
            if len(seen) >= bounded_limit:
                break
        return list(seen.values())


def trace_metrics() -> str:
    """Render trace statistics as Prometheus gauges."""
    with _TRACE_LOCK:
        total_spans = len(_RECENT_SPANS)
        error_spans = sum(1 for s in _RECENT_SPANS if s.status == "ERROR")
    if total_spans == 0:
        return ""
    lines = [
        "# HELP clashbolt_trace_spans_total Total traced spans in buffer",
        "# TYPE clashbolt_trace_spans_total gauge",
        f"clashbolt_trace_spans_total {total_spans}",
        "# HELP clashbolt_trace_spans_error Errored spans in buffer",
        "# TYPE clashbolt_trace_spans_error gauge",
        f"clashbolt_trace_spans_error {error_spans}",
    ]
    return "\n".join(lines) + "\n"
