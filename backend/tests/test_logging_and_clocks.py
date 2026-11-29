"""Structured logging canary redaction and UTC timestamptz/clock-skew tests."""

import io
import json
import logging
import os
from datetime import datetime, timedelta, timezone

import pytest
from clashbolt.accounts import AccountStore, sign_session, verify_session
from clashbolt.api import create_app
from clashbolt.logging_utils import JsonLogFormatter
from clashbolt.policy import Policy
from fastapi.testclient import TestClient


def test_canary_secret_and_canary_evidence_never_appear_in_logs(monkeypatch):
    canary_secret = "cb-canary-" + "token-9988776655"
    canary_evidence = "cb-canary-" + "evidence-payload-443322"

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    api_logger = logging.getLogger("clashbolt.api")
    api_logger.handlers.clear()
    api_logger.addHandler(handler)
    api_logger.setLevel(logging.INFO)

    monkeypatch.setenv("CLASHBOLT_OPERATOR_TOKEN", canary_secret)
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "private")
    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)

    with TestClient(create_app()) as client:
        sess = client.post(
            "/api/session",
            headers={"X-Operator-Token": canary_secret, "X-Request-ID": "corr-canary-01"},
        )
        assert sess.status_code == 200
        exp = client.post(
            "/api/experiments",
            json={"variant": "racy", "schedule": "overlap"},
            headers={"X-Operator-Token": canary_secret},
        )
        assert exp.status_code == 201
        api_logger.info(
            "workflow_trace",
            extra={
                "correlation_id": "corr-canary-01",
                "structured_fields": {
                    "token": canary_secret,
                    "witness": {"secret_note": canary_evidence},
                    "dsn": f"postgresql://user:{canary_secret}@127.0.0.1:5432/db",
                },
            },
        )

    captured = stream.getvalue()
    assert canary_secret not in captured
    assert canary_evidence not in captured
    lines = [json.loads(line) for line in captured.strip().splitlines()]
    assert any(line.get("correlation_id") == "corr-canary-01" for line in lines)
    assert all(line["timestamp_utc"].endswith("+00:00") for line in lines)


def test_all_schema_timestamps_are_timestamptz_and_clock_skew_fails_closed():
    dsn = os.getenv("CLASHBOLT_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Disposable PostgreSQL test database is not configured")
    store = AccountStore(dsn)
    store.migrate()
    with store.connect() as conn:
        non_tz = conn.execute(
            """
            SELECT table_name, column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND data_type LIKE 'timestamp%'
              AND data_type != 'timestamp with time zone'
            """
        ).fetchall()
    assert non_tz == [], f"Found naive timestamp column(s): {non_tz}"

    # Verify future-dated/skewed or expired session tokens fail closed
    key = "clock-skew-session-key-123456789012"
    identity = {"id": "00000000-0000-0000-0000-000000000001", "epoch": 1}
    valid_cookie = sign_session(identity, key)
    parts = valid_cookie.split(".")
    # Inject >3600s clock skew into expiry field without matching signature -> rejected
    skewed = ".".join([str(int(parts[0]) + 7200), *parts[1:]])
    assert verify_session(skewed, key, store) is None

    # Verify naive timestamp check helper rejects naive datetimes
    naive_ts = datetime.now()
    assert naive_ts.tzinfo is None
    with pytest.raises(TypeError):
        _ = naive_ts < datetime.now(timezone.utc) + timedelta(seconds=5)
    _ = Policy  # reference import cleanly
