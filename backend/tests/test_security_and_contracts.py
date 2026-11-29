"""Security header, bind guard, scrypt KDF, body/page bounds, and fixture allowlist tests."""

import json
import os
import re
from uuid import uuid4

import psycopg
import pytest
from clashbolt.accounts import KDF_ALGORITHM, AccountStore, _verify_password_digest
from clashbolt.api import MAX_REQUEST_BODY_BYTES, create_app
from clashbolt.experiment import ALLOWED_FIXTURES, TARGET_ID, verify_fixture_digest
from clashbolt.fixture_runner import main as fixture_runner_main
from clashbolt.server import is_loopback_host, validate_bind_config
from clashbolt.target_service import run_request
from fastapi.testclient import TestClient


def test_security_headers_present_on_api_and_static_html_and_hsts_on_tls(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        '<!doctype html><script type="module" src="/assets/app.js"></script>',
        encoding="utf-8",
    )
    (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    monkeypatch.setenv("CLASHBOLT_FRONTEND_DIST", str(dist))
    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "local")
    with TestClient(create_app()) as client:
        for path in ("/", "/api/catalog", "/api/does-not-exist"):
            resp = client.get(path)
            csp = resp.headers.get("content-security-policy", "")
            assert "default-src 'self'" in csp
            assert "object-src 'none'" in csp
            assert "frame-ancestors 'none'" in csp
            assert "base-uri 'none'" in csp
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("referrer-policy") == "no-referrer"
            assert "x-request-id" in {k.lower() for k in resp.headers}
            assert "strict-transport-security" not in {k.lower() for k in resp.headers}

    monkeypatch.setenv("CLASHBOLT_TLS_ENABLED", "1")
    with TestClient(create_app()) as tls_client:
        resp = tls_client.get("/api/health")
        assert "max-age=" in resp.headers.get("strict-transport-security", "")


def test_startup_bind_guard_refuses_non_loopback_without_tls_and_accounts(tmp_path, monkeypatch):
    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("localhost")
    assert is_loopback_host("::1")
    assert not is_loopback_host("0.0.0.0")
    assert not is_loopback_host("192.168.1.10")

    with pytest.raises(ValueError, match="CLASHBOLT_ACCESS_MODE=accounts"):
        validate_bind_config("0.0.0.0", access_mode="local")
    with pytest.raises(ValueError, match="CLASHBOLT_ACCESS_MODE=accounts"):
        validate_bind_config("0.0.0.0", access_mode="private")
    with pytest.raises(ValueError, match="TLS certificate"):
        validate_bind_config("0.0.0.0", access_mode="accounts")

    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    cert.write_text("dummy-cert", encoding="utf-8")
    key.write_text("dummy-key", encoding="utf-8")
    validate_bind_config(
        "0.0.0.0",
        access_mode="accounts",
        tls_certfile=str(cert),
        tls_keyfile=str(key),
    )

    monkeypatch.setenv("CLASHBOLT_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "local")
    with pytest.raises(ValueError, match="accounts"):
        create_app()


def test_scrypt_kdf_and_legacy_pbkdf2_migration_plus_no_plaintext():
    dsn = os.getenv("CLASHBOLT_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Disposable PostgreSQL test database is not configured")
    assert KDF_ALGORITHM == "scrypt"
    store = AccountStore(dsn)
    store.migrate()
    with store.connect() as conn:
        conn.execute("TRUNCATE account_login_throttle, local_account CASCADE")

    pw = "memory-hard-secret-phrase-01"
    uid = store.create_account("scrypt.user", "operator", pw)
    with store.connect() as conn:
        row = conn.execute(
            "SELECT salt, password_hash FROM local_account WHERE id = %s",
            (uid,),
        ).fetchone()
    assert row["password_hash"].startswith(b"scrypt$16384$8$1$")
    assert pw.encode() not in row["password_hash"]
    assert store.authenticate("scrypt.user", pw) is not None

    # Verify backward compatibility & transparent re-hash from PBKDF2 to scrypt
    import hashlib
    legacy_hash = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), row["salt"], 450_000, dklen=32)
    with store.connect() as conn:
        conn.execute(
            "UPDATE local_account SET password_hash = %s WHERE id = %s",
            (legacy_hash, uid),
        )
    ok, upgrade = _verify_password_digest(pw, row["salt"], legacy_hash)
    assert ok and upgrade
    assert store.authenticate("scrypt.user", pw) is not None
    with store.connect() as conn:
        migrated = conn.execute(
            "SELECT password_hash FROM local_account WHERE id = %s",
            (uid,),
        ).fetchone()["password_hash"]
    assert migrated.startswith(b"scrypt$16384$8$1$")


def test_body_size_limit_unified_errors_and_list_pagination(monkeypatch):
    dsn = os.getenv("CLASHBOLT_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Disposable PostgreSQL test database is not configured")
    store = AccountStore(dsn)
    store.migrate()
    monkeypatch.setenv("CLASHBOLT_DATABASE_URL", dsn)
    monkeypatch.setenv("CLASHBOLT_OPERATOR_TOKEN", "bounds-test-op-token")
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "local")
    with TestClient(create_app()) as client:
        oversized = json.dumps({"variant": "racy", "schedule": "overlap", "pad": "x" * 70_000})
        assert len(oversized.encode("utf-8")) > MAX_REQUEST_BODY_BYTES
        resp = client.post(
            "/api/experiments",
            content=oversized,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 413
        body = resp.json()
        assert set(body) == {"code", "detail", "request_id"}
        assert body["code"] == "payload_too_large"

        # Structured error format without traceback on malformed payloads
        for bad_payload in ("{not-json", {"variant": "unknown", "extra": 1}, None):
            r = client.post("/api/experiments", json=bad_payload) if isinstance(
                bad_payload, dict
            ) else client.post(
                "/api/experiments",
                content=str(bad_payload),
                headers={"Content-Type": "application/json"},
            )
            assert r.status_code == 422
            eb = r.json()
            assert set(eb) == {"code", "detail", "request_id"}
            assert "Traceback" not in eb["detail"]

        # Bound pagination across every list endpoint at limit+1
        headers = {"X-Operator-Token": "bounds-test-op-token"}
        run_id = str(uuid4())
        for route in (
            "/api/runs?limit=101",
            f"/api/runs/{run_id}/events?limit=101",
            "/api/oracle/proposals?limit=101",
            "/api/oracle/audit?limit=101",
            "/api/tool-audit?limit=101",
            f"/api/runs/{run_id}/exports?limit=51",
        ):
            r = client.get(route, headers=headers)
            assert r.status_code == 422, f"Expected 422 pagination bound for {route}"


def test_unhandled_exception_returns_generic_structured_error_without_traceback(monkeypatch):
    from clashbolt import api as api_mod

    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
    app = api_mod.create_app()

    @app.get("/api/test-boom")
    def boom():
        raise RuntimeError("sensitive internal psycopg host password=secret_leak")

    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.get("/api/test-boom")
        assert resp.status_code == 500
        body = resp.json()
        assert body["code"] == "internal_error"
        assert body["detail"] == "Internal server error"
        assert "secret_leak" not in json.dumps(body)
        assert "Traceback" not in json.dumps(body)
        assert isinstance(body["request_id"], str) and body["request_id"]


def test_every_list_route_declares_bounded_limit_parameter():
    app = create_app()
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if "GET" not in methods:
            continue
        is_list_route = path in (
            "/api/runs",
            "/api/oracle/proposals",
            "/api/oracle/audit",
            "/api/tool-audit",
            "/api/auth/projects",
        ) or path.endswith(("/events", "/exports", "/reviews"))
        if is_list_route:
            sig_params = route.dependant.query_params
            assert any(p.name == "limit" for p in sig_params), f"Unbounded list route: {path}"


def test_fixture_digest_allowlist_blocks_altered_or_unregistered_fixtures(monkeypatch):
    verify_fixture_digest(TARGET_ID, ALLOWED_FIXTURES[TARGET_ID])
    with pytest.raises(ValueError, match="Unregistered fixture target"):
        verify_fixture_digest("arbitrary-external-url")
    with pytest.raises(ValueError, match="digest mismatch"):
        verify_fixture_digest(TARGET_ID, "0" * 64)
    with pytest.raises(ValueError, match="payload digest mismatch"):
        verify_fixture_digest(
            TARGET_ID,
            ALLOWED_FIXTURES[TARGET_ID],
            fixture_payload={"initial_stock": 99},
        )
    monkeypatch.setitem(ALLOWED_FIXTURES, TARGET_ID, "f" * 64)
    with pytest.raises(ValueError, match="digest mismatch"):
        run_request(b'{"variant":"racy","schedule":"overlap"}')
    monkeypatch.setattr("sys.argv", ["fixture_runner", "racy", "overlap"])
    with pytest.raises(ValueError, match="digest mismatch"):
        fixture_runner_main()
    assert re.fullmatch(r"[0-9a-f]{64}", ALLOWED_FIXTURES[TARGET_ID])
    _ = psycopg.Error  # keep imported reference live for DB context symmetry
