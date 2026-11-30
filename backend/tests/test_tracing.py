"""Tests for clashbolt.tracing — distributed tracing primitives."""

import threading

import pytest
from clashbolt.tracing import (
    _RECENT_SPANS,
    _TRACE_LOCK,
    Span,
    _store_span,
    format_traceparent,
    get_trace,
    parse_traceparent,
    recent_traces,
    trace_metrics,
    trace_span,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _isolate_spans():
    """Clear span storage before each test."""
    with _TRACE_LOCK:
        _RECENT_SPANS.clear()
    yield


# ---------------------------------------------------------------------------
# Span
# ---------------------------------------------------------------------------
class TestSpan:
    def test_basic_creation(self):
        span = Span(name="test-op", trace_id="a" * 32)
        assert span.name == "test-op"
        assert span.trace_id == "a" * 32
        assert len(span.span_id) == 16
        assert span.parent_span_id is None
        assert span.status == "OK"
        assert span.end_time is None
        assert span.duration_ms is None

    def test_explicit_span_id(self):
        span = Span(name="op", trace_id="b" * 32, span_id="cc" * 8)
        assert span.span_id == "cc" * 8

    def test_set_attribute(self):
        span = Span(name="op", trace_id="a" * 32)
        span.set_attribute("http.method", "GET")
        span.set_attribute("http.status_code", 200)
        assert span.attributes["http.method"] == "GET"
        assert span.attributes["http.status_code"] == 200

    def test_set_error(self):
        span = Span(name="op", trace_id="a" * 32)
        span.set_error("connection refused")
        assert span.status == "ERROR"
        assert span.attributes["error.message"] == "connection refused"

    def test_finish(self):
        span = Span(name="op", trace_id="a" * 32)
        span.finish()
        assert span.end_time is not None
        assert isinstance(span.duration_ms, float)
        assert span.duration_ms >= 0

    def test_to_dict(self):
        span = Span(name="op", trace_id="a" * 32, parent_span_id="bb" * 8)
        span.set_attribute("key", "val")
        span.finish()
        d = span.to_dict()
        assert d["trace_id"] == "a" * 32
        assert d["parent_span_id"] == "bb" * 8
        assert d["name"] == "op"
        assert d["status"] == "OK"
        assert "duration_ms" in d
        assert d["attributes"]["key"] == "val"

    def test_to_dict_no_parent(self):
        span = Span(name="op", trace_id="a" * 32)
        d = span.to_dict()
        assert "parent_span_id" not in d


# ---------------------------------------------------------------------------
# parse_traceparent
# ---------------------------------------------------------------------------
class TestParseTraceparent:
    def test_valid_header(self):
        hdr = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
        result = parse_traceparent(hdr)
        assert result is not None
        trace_id, parent_id = result
        assert trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
        assert parent_id == "00f067aa0ba902b7"

    def test_none_header(self):
        assert parse_traceparent(None) is None

    def test_empty_header(self):
        assert parse_traceparent("") is None

    def test_wrong_part_count(self):
        assert parse_traceparent("00-abc") is None

    def test_wrong_trace_id_length(self):
        assert parse_traceparent("00-abc-00f067aa0ba902b7-01") is None

    def test_wrong_span_id_length(self):
        assert parse_traceparent(f"00-{'a' * 32}-abc-01") is None

    def test_non_hex_trace_id(self):
        assert parse_traceparent(f"00-{'g' * 32}-{'a' * 16}-01") is None

    def test_rejects_all_zero_trace_or_span_and_ff_version(self):
        assert parse_traceparent(f"00-{'0' * 32}-{'a' * 16}-01") is None
        assert parse_traceparent(f"00-{'a' * 32}-{'0' * 16}-01") is None
        assert parse_traceparent(f"ff-{'a' * 32}-{'b' * 16}-01") is None
        assert parse_traceparent(f"00-+{'a' * 31}-{'b' * 16}-01") is None

    def test_span_scrubs_secrets_and_caps_attributes(self):
        span = Span(name="op", trace_id="a" * 32)
        span.set_attribute("dsn", "postgresql://u:p@host:5432/db")
        assert "u:p" not in span.attributes["dsn"]
        for i in range(80):
            span.set_attribute(f"k{i}", "v")
        assert len(span.attributes) == 64


# ---------------------------------------------------------------------------
# format_traceparent
# ---------------------------------------------------------------------------
class TestFormatTraceparent:
    def test_format(self):
        result = format_traceparent("a" * 32, "b" * 16)
        assert result == f"00-{'a' * 32}-{'b' * 16}-01"


# ---------------------------------------------------------------------------
# trace_span context manager
# ---------------------------------------------------------------------------
class TestTraceSpan:
    def test_creates_and_stores_span(self):
        with trace_span("test-operation") as span:
            span.set_attribute("key", "value")
        assert span.end_time is not None
        assert span.status == "OK"
        stored = get_trace(span.trace_id)
        assert len(stored) == 1
        assert stored[0]["name"] == "test-operation"

    def test_auto_generates_trace_id(self):
        with trace_span("op") as span:
            pass
        assert len(span.trace_id) == 32

    def test_respects_explicit_trace_id(self):
        tid = "f" * 32
        with trace_span("op", trace_id=tid) as span:
            pass
        assert span.trace_id == tid

    def test_nested_spans_share_trace_id(self):
        with trace_span("parent") as parent:
            with trace_span("child") as child:
                pass
        assert child.trace_id == parent.trace_id
        assert child.parent_span_id == parent.span_id

    def test_error_records_status(self):
        with pytest.raises(ValueError):
            with trace_span("failing") as span:
                raise ValueError("boom")
        assert span.status == "ERROR"
        assert span.end_time is not None


# ---------------------------------------------------------------------------
# _store_span / get_trace / recent_traces
# ---------------------------------------------------------------------------
class TestSpanStorage:
    def test_get_trace_returns_matching(self):
        s1 = Span(name="a", trace_id="aa" * 16)
        s1.finish()
        _store_span(s1)
        s2 = Span(name="b", trace_id="bb" * 16)
        s2.finish()
        _store_span(s2)
        result = get_trace("aa" * 16)
        assert len(result) == 1
        assert result[0]["name"] == "a"

    def test_get_trace_empty(self):
        assert get_trace("nonexistent" * 3) == []

    def test_recent_traces_deduplicates(self):
        tid = "cc" * 16
        for i in range(3):
            s = Span(name=f"op-{i}", trace_id=tid)
            s.finish()
            _store_span(s)
        traces = recent_traces()
        matching = [t for t in traces if t["trace_id"] == tid]
        assert len(matching) == 1

    def test_recent_traces_limit(self):
        for i in range(10):
            s = Span(name=f"op-{i}", trace_id=f"{i + 1:032x}")
            s.finish()
            _store_span(s)
        limited = recent_traces(limit=5)
        assert len(limited) == 5


# ---------------------------------------------------------------------------
# trace_metrics
# ---------------------------------------------------------------------------
class TestTraceMetrics:
    def test_empty_returns_empty_string(self):
        assert trace_metrics() == ""

    def test_metrics_output(self):
        s1 = Span(name="ok-op", trace_id="dd" * 16)
        s1.finish()
        _store_span(s1)
        s2 = Span(name="err-op", trace_id="ee" * 16)
        s2.set_error("fail")
        s2.finish()
        _store_span(s2)
        output = trace_metrics()
        assert "clashbolt_trace_spans_total 2" in output
        assert "clashbolt_trace_spans_error 1" in output

    def test_thread_safety(self):
        """Concurrent store + query must not crash."""
        errors: list[Exception] = []

        def writer():
            try:
                for i in range(50):
                    s = Span(name=f"w-{i}", trace_id=f"{i + 1:032x}")
                    s.finish()
                    _store_span(s)
            except Exception as exc:
                errors.append(exc)

        def reader():
            try:
                for _ in range(50):
                    recent_traces()
                    trace_metrics()
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=writer),
            threading.Thread(target=reader),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
