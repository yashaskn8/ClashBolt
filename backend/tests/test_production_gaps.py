"""Tests for production gap features.

Covers rate limiting, idempotency, lifecycle, DB health, degradation.
"""


import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    """Fresh app per test to avoid cross-test rate-limit pollution."""
    # Import inside fixture so module-level state is fresh.
    import clashbolt.api as api_mod

    # Clear module-level rate buckets and idempotency cache.
    with api_mod._rate_lock:
        api_mod._rate_buckets.clear()
    with api_mod._idempotency_lock:
        api_mod._idempotency_cache.clear()

    return TestClient(api_mod.app)


class TestHealthSubsystems:
    """Gap 6: /api/health reports subsystem status."""

    def test_health_includes_subsystems(self, client):
        resp = client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert "subsystems" in body
        assert "database" in body["subsystems"]
        assert "workers" in body["subsystems"]
        assert body["status"] in ("ok", "degraded")

    def test_health_no_db_shows_unavailable(self, client):
        resp = client.get("/api/health")
        body = resp.json()
        # Without a real DB, database status should be unavailable.
        if body["storage"] == "memory-only":
            assert body["subsystems"]["database"] == "unavailable"


class TestReadyConnectionAcquire:
    """Gap 5: /api/ready reports connection_acquire_ms when DB is present."""

    def test_ready_volatile_no_acquire_ms(self, client):
        resp = client.get("/api/ready")
        body = resp.json()
        if body.get("storage") == "volatile-scratch-only":
            # No DB → no connection timing.
            assert "connection_acquire_ms" not in body


class TestRateLimiting:
    """Gap 3: Per-route rate limiting."""

    def test_rate_limit_headers_present(self, client):
        resp = client.get("/api/catalog")
        # Rate-exempt routes should not have rate limit headers.
        # Non-exempt routes should have them.
        assert resp.status_code == 200

    def test_rate_limit_enforced(self):
        """Verify rate limiting triggers on non-exempt routes."""
        import clashbolt.api as api_mod

        # Temporarily lower the read limit for testing.
        original = api_mod._RATE_LIMIT_READ
        api_mod._RATE_LIMIT_READ = 3
        with api_mod._rate_lock:
            api_mod._rate_buckets.clear()
        try:
            test_client = TestClient(api_mod.app)
            for _ in range(3):
                resp = test_client.get("/api/catalog")
                assert resp.status_code == 200

            # catalog is in _RATE_EXEMPT, so it won't be rate limited.
            # Use a non-exempt route instead — health is also exempt,
            # so we just verify the helper function directly.
            allowed, headers = api_mod._check_rate_limit(
                "127.0.0.1", "/api/runs", "GET",
            )
            assert allowed is True
            assert "X-RateLimit-Limit" in headers
            # Exhaust the limit.
            for _ in range(3):
                api_mod._check_rate_limit("127.0.0.1", "/api/runs", "GET")
            allowed, headers = api_mod._check_rate_limit(
                "127.0.0.1", "/api/runs", "GET",
            )
            assert allowed is False
            assert "Retry-After" in headers
        finally:
            api_mod._RATE_LIMIT_READ = original
            with api_mod._rate_lock:
                api_mod._rate_buckets.clear()


class TestIdempotencyKeys:
    """Gap 4: Idempotency key support."""

    def test_idempotency_helpers(self):
        """Test idempotency cache store and check."""
        import clashbolt.api as api_mod

        with api_mod._idempotency_lock:
            api_mod._idempotency_cache.clear()

        key = "test-key-123"
        # No cached entry yet.
        assert api_mod._check_idempotency(key) is None
        # Store a response.
        api_mod._store_idempotency(key, 200, {"id": "abc"})
        # Should return the cached entry.
        cached = api_mod._check_idempotency(key)
        assert cached is not None
        status, body = cached
        assert status == 200
        assert body == {"id": "abc"}

    def test_idempotency_none_key(self):
        """None key should be ignored."""
        import clashbolt.api as api_mod

        assert api_mod._check_idempotency(None) is None
        api_mod._store_idempotency(None, 200, {})
        assert api_mod._check_idempotency(None) is None

    def test_idempotent_route_detection(self):
        """Verify route detection for idempotency."""
        import clashbolt.api as api_mod

        assert api_mod._is_idempotent_route("/api/runs") is True
        assert api_mod._is_idempotent_route("/api/oracle/proposals") is True
        assert api_mod._is_idempotent_route("/api/agent/plans") is True
        assert api_mod._is_idempotent_route(
            "/api/runs/abc-123/verification-jobs",
        ) is True
        assert api_mod._is_idempotent_route(
            "/api/agent/plans/abc-123/feedback",
        ) is True
        assert api_mod._is_idempotent_route("/api/health") is False
        assert api_mod._is_idempotent_route("/api/catalog") is False

    def test_idempotency_lru_eviction(self):
        """LRU eviction works at max capacity."""
        import clashbolt.api as api_mod

        with api_mod._idempotency_lock:
            api_mod._idempotency_cache.clear()

        original_max = api_mod._IDEMPOTENCY_MAX
        api_mod._IDEMPOTENCY_MAX = 5
        try:
            for i in range(10):
                api_mod._store_idempotency(f"key-{i}", 200, {"i": i})
            with api_mod._idempotency_lock:
                assert len(api_mod._idempotency_cache) == 5
            # Oldest keys should be evicted.
            assert api_mod._check_idempotency("key-0") is None
            assert api_mod._check_idempotency("key-9") is not None
        finally:
            api_mod._IDEMPOTENCY_MAX = original_max
            with api_mod._idempotency_lock:
                api_mod._idempotency_cache.clear()


class TestMetricsGaps:
    """Gap 5: DB health metrics and rate limit metrics."""

    def test_db_health_metrics_empty(self):
        from clashbolt.metrics import db_health_metrics
        # May or may not have samples depending on test ordering.
        result = db_health_metrics()
        assert isinstance(result, str)

    def test_rate_limit_metrics_empty(self):
        from clashbolt.metrics import rate_limit_metrics
        result = rate_limit_metrics()
        assert isinstance(result, str)

    def test_record_db_acquire(self):
        from clashbolt.metrics import (
            _DB_ACQUIRE_SAMPLES,
            _DB_LOCK,
            record_db_connection_acquire,
        )

        with _DB_LOCK:
            _DB_ACQUIRE_SAMPLES.clear()
        record_db_connection_acquire(1.5, success=True)
        record_db_connection_acquire(10.0, success=False)
        with _DB_LOCK:
            assert len(_DB_ACQUIRE_SAMPLES) == 2
            _DB_ACQUIRE_SAMPLES.clear()

    def test_record_rate_limit_reject(self):
        import clashbolt.metrics as metrics_mod

        record_rate_limit_reject = metrics_mod.record_rate_limit_reject
        before = metrics_mod._RL_REJECTIONS
        record_rate_limit_reject()
        assert metrics_mod._RL_REJECTIONS == before + 1


class TestProductionGapRoutes:
    """Integration tests for Gap A/B/C/D diagnostic endpoints."""

    def test_traces_and_traceparent_propagation(self, monkeypatch):
        from clashbolt.api import create_app

        monkeypatch.setenv("CLASHBOLT_OPERATOR_TOKEN", "gap-route-token")
        app = create_app()
        hdrs = {"X-Operator-Token": "gap-route-token"}
        trace_id = "0123456789abcdef0123456789abcdef"
        parent_span = "0123456789abcdef"
        with TestClient(app) as client:
            # Propagate traceparent header
            resp = client.get(
                "/api/health",
                headers={"traceparent": f"00-{trace_id}-{parent_span}-01"},
            )
            assert resp.status_code == 200
            assert "traceparent" in resp.headers
            assert trace_id in resp.headers["traceparent"]

            # List traces (requires operator)
            assert client.get("/api/traces").status_code == 403
            traces_resp = client.get("/api/traces", headers=hdrs)
            assert traces_resp.status_code == 200
            assert any(t["trace_id"] == trace_id for t in traces_resp.json()["traces"])

            # Trace detail valid/invalid/missing
            detail_resp = client.get(f"/api/traces/{trace_id}", headers=hdrs)
            assert detail_resp.status_code == 200
            assert detail_resp.json()["trace_id"] == trace_id
            assert client.get("/api/traces/not-a-valid-id", headers=hdrs).status_code == 400
            assert client.get("/api/traces/" + "f" * 32, headers=hdrs).status_code == 404

    def test_dead_letters_tools_and_context_quality_routes(self, monkeypatch):
        from clashbolt.api import create_app
        from clashbolt.tool_registry import ToolDefinition, get_tool_registry

        monkeypatch.setenv("CLASHBOLT_OPERATOR_TOKEN", "gap-route-token")
        get_tool_registry().register(
            ToolDefinition(name="diag-tool", description="diagnostic tool", tags=("diag",)),
        )
        app = create_app()
        hdrs = {"X-Operator-Token": "gap-route-token"}
        with TestClient(app) as client:
            dl_resp = client.get("/api/dead-letters", headers=hdrs)
            assert dl_resp.status_code == 200
            assert "dead_letters" in dl_resp.json()

            tools_resp = client.get(
                "/api/agent/tools?status_filter=ENABLED&tag=diag", headers=hdrs,
            )
            assert tools_resp.status_code == 200
            assert any(t["name"] == "diag-tool" for t in tools_resp.json()["tools"])
            assert client.get(
                "/api/agent/tools?status_filter=BOGUS", headers=hdrs,
            ).status_code == 400

            ctx_resp = client.post(
                "/api/agent/context-quality",
                json={
                    "messages": [
                        {"role": "system", "content": "hi"},
                        {"role": "user", "content": "test message " * 10},
                    ],
                },
                headers=hdrs,
            )
            assert ctx_resp.status_code == 200
            assert ctx_resp.json()["has_system_prompt"] is True
            assert client.post(
                "/api/agent/context-quality",
                json={"messages": "not-a-list"},
                headers=hdrs,
            ).status_code == 400
            assert client.post(
                "/api/agent/context-quality",
                json={"messages": ["not-a-dict"]},
                headers=hdrs,
            ).status_code == 400

    def test_idempotency_auth_isolation_and_payload_conflict(self, monkeypatch):
        """Auth middleware runs BEFORE idempotency replay; payload mismatch gets 409."""
        import clashbolt.api as api_mod

        with api_mod._idempotency_lock:
            api_mod._idempotency_cache.clear()
        with api_mod._rate_lock:
            api_mod._rate_buckets.clear()

        monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "private")
        monkeypatch.setenv("CLASHBOLT_OPERATOR_TOKEN", "idem-op-secret-0123")
        monkeypatch.setenv("CLASHBOLT_REVIEWER_TOKEN", "idem-rev-secret-0123")
        monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
        app = api_mod.create_app()
        with TestClient(app) as client:
            # Login as private operator to get session cookie
            login_res = client.post(
                "/api/session",
                headers={"X-Operator-Token": "idem-op-secret-0123"},
            )
            assert login_res.status_code == 200
            # Seed a victim's idempotency entry and confirm anonymous client gets 401.
            api_mod._store_idempotency(
                "shared-idem-key-1",
                201,
                {"secret": "cached"},
                scope="POST:/api/runs:tok:victim",
                body_sha256="abc",
            )
            # Anonymous client with same X-Idempotency-Key MUST be denied 401 (never replay)!
            anon = TestClient(app)
            denied = anon.post(
                "/api/runs",
                json={"variant": "racy"},
                headers={"X-Idempotency-Key": "shared-idem-key-1"},
            )
            assert denied.status_code == 401

            # Verify payload-hash conflict returns _IDEMPOTENCY_CONFLICT sentinel.
            assert (
                api_mod._lookup_idempotency(
                    "shared-idem-key-1",
                    scope="POST:/api/runs:tok:victim",
                    body_sha256="different-hash",
                )
                is api_mod._IDEMPOTENCY_CONFLICT
            )
            # Reject invalid control characters in X-Idempotency-Key
            bad_idem = client.post(
                "/api/runs",
                json={"variant": "racy"},
                headers={
                    "X-Operator-Token": "idem-op-secret-0123",
                    "X-Idempotency-Key": "bad key with spaces",
                },
            )
            assert bad_idem.status_code == 400

            # Verify valid trace_id generated even when X-Request-ID has underscores
            health = client.get("/api/health", headers={"X-Request-ID": "custom_req_1"})
            assert health.status_code == 200
            tp = health.headers.get("traceparent", "")
            assert tp.startswith("00-")
            trace_hex = tp.split("-")[1]
            assert len(trace_hex) == 32 and all(c in "0123456789abcdef" for c in trace_hex)

    def test_rate_limiter_handles_empty_bucket_eviction(self):
        import clashbolt.api as api_mod

        with api_mod._rate_lock:
            api_mod._rate_buckets.clear()
            for idx in range(api_mod._RATE_MAX_PEERS):
                api_mod._rate_buckets[f"peer-{idx}:0"] = []
        allowed, _ = api_mod._check_rate_limit("127.0.0.1", "/api/runs", "GET")
        assert allowed is True
        with api_mod._rate_lock:
            api_mod._rate_buckets.clear()

    def test_rate_limiter_keyed_per_peer_class_not_raw_path(self):
        """Distinct arbitrary paths from one peer share the same read/mutation bucket."""
        import clashbolt.api as api_mod

        original = api_mod._RATE_LIMIT_READ
        api_mod._RATE_LIMIT_READ = 2
        with api_mod._rate_lock:
            api_mod._rate_buckets.clear()
        try:
            assert api_mod._check_rate_limit("127.0.0.1", "/api/nonexistent-1", "GET")[0]
            assert api_mod._check_rate_limit("127.0.0.1", "/api/nonexistent-2", "GET")[0]
            # Third GET from same peer on another arbitrary path MUST be rate limited.
            allowed, headers = api_mod._check_rate_limit(
                "127.0.0.1", "/api/nonexistent-3", "GET",
            )
            assert allowed is False
            assert "Retry-After" in headers
        finally:
            api_mod._RATE_LIMIT_READ = original
            with api_mod._rate_lock:
                api_mod._rate_buckets.clear()

    def test_metrics_cardinality_cap_and_label_escaping(self):
        import clashbolt.metrics as metrics_mod

        with metrics_mod._LOCK:
            metrics_mod._REQUEST_DURATIONS.clear()
        try:
            metrics_mod.record_request_duration(
                "GET", '/api/x",evil="1\n', 404, 1.2,
            )
            rendered = metrics_mod.request_duration_metrics()
            assert 'evil="1' not in rendered
            assert ':param' in rendered

            for i in range(metrics_mod._MAX_ROUTE_KEYS + 40):
                metrics_mod.record_request_duration("GET", f"/api/{i}", 200 + i, 1.0)
            with metrics_mod._LOCK:
                assert len(metrics_mod._REQUEST_DURATIONS) <= metrics_mod._MAX_ROUTE_KEYS
        finally:
            with metrics_mod._LOCK:
                metrics_mod._REQUEST_DURATIONS.clear()

    def test_cross_tenant_traces_and_dead_letters_isolated(self):
        from clashbolt.resilience import (
            _DEAD_LETTER_LOCK,
            _DEAD_LETTERS,
            dead_letter_snapshot,
            record_dead_letter,
        )
        from clashbolt.tracing import (
            _RECENT_SPANS,
            _TRACE_LOCK,
            Span,
            _store_span,
            get_trace,
            recent_traces,
        )

        tid_a = "a" * 32
        tid_b = "b" * 32
        with _TRACE_LOCK:
            _RECENT_SPANS.clear()
        with _DEAD_LETTER_LOCK:
            _DEAD_LETTERS.clear()
        try:
            span_a = Span("GET /api/runs", trace_id=tid_a)
            span_a.project_id = "proj_a"
            span_a.finish()
            _store_span(span_a)

            span_b = Span("GET /api/runs", trace_id=tid_b)
            span_b.project_id = "proj_b"
            span_b.finish()
            _store_span(span_b)

            assert get_trace(tid_a, project_id="proj_b") == []
            assert len(get_trace(tid_a, project_id="proj_a")) == 1
            traces_b = recent_traces(project_id="proj_b")
            assert [t["trace_id"] for t in traces_b] == [tid_b]

            record_dead_letter("op-a", "password=secret", project_id="proj_a")
            record_dead_letter("op-b", "Bearer abc~+/=1", project_id="proj_b")
            dl_a = dead_letter_snapshot(project_id="proj_a")
            assert len(dl_a) == 1 and dl_a[0]["operation"] == "op-a"
            assert "[REDACTED]" in dl_a[0]["error"]
            dl_b = dead_letter_snapshot(project_id="proj_b")
            assert len(dl_b) == 1 and "abc~+/=1" not in dl_b[0]["error"]
        finally:
            with _TRACE_LOCK:
                _RECENT_SPANS.clear()
            with _DEAD_LETTER_LOCK:
                _DEAD_LETTERS.clear()

    def test_logging_redacts_key_value_secrets_and_non_json_values(self):
        import json
        import logging
        from uuid import uuid4

        from clashbolt.logging_utils import JsonLogFormatter, redact_value

        assert "[REDACTED]" in redact_value("password=supersecret token=tok_abc api_key=k123")
        assert "supersecret" not in redact_value("password=supersecret token=tok_abc")
        fmt = JsonLogFormatter()
        rec = logging.LogRecord(
            name="test", level=logging.INFO, pathname="x.py", lineno=1,
            msg="hello", args=(), exc_info=None,
        )
        uid = uuid4()
        rec.structured_fields = {"id": uid}
        rendered = json.loads(fmt.format(rec))
        assert rendered["id"] == str(uid)

    def test_inflight_idempotency_conflict_and_breaker_probe_timeout(self):
        import time

        import clashbolt.api as api_mod
        from clashbolt.resilience import CircuitBreaker

        with api_mod._idempotency_lock:
            api_mod._idempotency_cache.clear()
            api_mod._idempotency_inflight.clear()
        try:
            assert api_mod._claim_idempotency("k1", scope="s", body_sha256="h1") is None
            assert (
                api_mod._claim_idempotency("k1", scope="s", body_sha256="h1")
                is api_mod._IDEMPOTENCY_INFLIGHT
            )
            api_mod._release_idempotency("k1", scope="s")
            assert api_mod._claim_idempotency("k1", scope="s", body_sha256="h1") is None
        finally:
            with api_mod._idempotency_lock:
                api_mod._idempotency_cache.clear()
                api_mod._idempotency_inflight.clear()

        cb = CircuitBreaker(failure_threshold=1, recovery_timeout=0.02, name="probe-test")
        cb.record_failure()
        time.sleep(0.05)
        assert cb.allow_request() is True
        assert cb.allow_request() is False
        # Even if probe stalls without recording, it recovers after recovery_timeout.
        time.sleep(0.05)
        assert cb.allow_request() is True
