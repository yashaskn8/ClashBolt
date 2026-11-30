"""Enumerate every FastAPI route and assert explicit auth/role enforcement (SH-UX-03)."""

import os
from uuid import uuid4

from clashbolt.accounts import AccountStore
from clashbolt.api import create_app
from fastapi.testclient import TestClient

PUBLIC_ALLOWLIST = {
    ("GET", "/api/health"),
    ("GET", "/api/ready"),
    ("GET", "/api/catalog"),
    ("GET", "/api/release-profile"),
    ("POST", "/api/auth/login"),
    ("GET", "/api/session"),
    ("POST", "/api/session"),
}

CAPABILITY_ONLY = {("POST", "/api/agent/tools/run")}


def test_every_api_route_has_explicit_auth_or_allowlist_and_blocks_anon(monkeypatch):
    dsn = os.getenv("CLASHBOLT_TEST_DATABASE_URL")
    app = create_app()
    discovered: set[tuple[str, str]] = set()
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith("/api/"):
            continue
        for method in ops:
            upper = method.upper()
            if upper not in ("HEAD", "OPTIONS"):
                discovered.add((upper, path))

    assert ("GET", "/api/release-profile") in discovered
    assert ("GET", "/api/agent/ai-status") in discovered
    assert ("POST", "/api/agent/ai-kill-switch") in discovered

    # Private mode: anonymous callers reach only PUBLIC_ALLOWLIST; protected routes fail closed.
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "private")
    monkeypatch.setenv("CLASHBOLT_OPERATOR_TOKEN", "route-inventory-op-token")
    monkeypatch.setenv("CLASHBOLT_REVIEWER_TOKEN", "route-inventory-rev-token")
    if dsn:
        monkeypatch.setenv("CLASHBOLT_DATABASE_URL", dsn)
    else:
        monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)

    private_app = create_app()
    with TestClient(private_app) as client:
        assert client.get("/api/release-profile").status_code == 200
        rp = client.get("/api/release-profile").json()
        assert rp["scope"] == "SYNTHETIC_FIXTURE_ONLY"
        assert rp["evidence_class"] == "DEVELOPER_CONTROLLED"
        assert rp["ai_enabled_by_default"] is False
        assert rp["external_promotion_eligible"] is False
        assert "synthetic-counter-lost-update" in rp["supported_targets"]

        uid = str(uuid4())
        for method, path in sorted(discovered):
            concrete = path.replace("{run_id}", uid).replace("{proposal_id}", uid)
            concrete = concrete.replace("{plan_id}", uid).replace("{capability_id}", uid)
            concrete = concrete.replace("{job_id}", uid)
            if (method, path) in PUBLIC_ALLOWLIST:
                if method == "GET":
                    assert client.get(concrete).status_code in (200, 503)
                continue
            if (method, path) in CAPABILITY_ONLY:
                resp = client.post(
                    concrete,
                    json={"variant": "racy", "schedule": "overlap", "plan_id": uid},
                )
                assert resp.status_code in (403, 503)
                continue
            resp = client.request(method, concrete)
            assert resp.status_code in (401, 403), (
                f"Anonymous {method} {path} unexpectedly returned {resp.status_code}"
            )

    # Test operator-authenticated toggle for AI kill-switch reflects in /api/release-profile
    from clashbolt.model_planner import set_ai_disabled

    set_ai_disabled(False)
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "local")
    try:
        with TestClient(create_app()) as local_client:
            res_toggle = local_client.post(
                "/api/agent/ai-kill-switch",
                json={"disabled": True},
                headers={"X-Operator-Token": "route-inventory-op-token"},
            )
            assert res_toggle.status_code == 200
            assert res_toggle.json()["kill_switch_active"] is True
            assert (
                local_client.get("/api/release-profile").json()["ai_kill_switch_active"]
                is True
            )
            assert local_client.get("/api/agent/ai-status").json()["kill_switch_active"] is True
    finally:
        set_ai_disabled(False)

    if dsn:
        store = AccountStore(dsn)
        store.migrate()
        monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "accounts")
        monkeypatch.setenv("CLASHBOLT_SESSION_SECRET", "route-inventory-session-secret-0001")
        monkeypatch.setenv("CLASHBOLT_DATABASE_URL", dsn)
        with TestClient(create_app()) as acc_client:
            assert acc_client.get("/api/release-profile").status_code == 200
            assert acc_client.get("/api/agent/ai-status").status_code == 401
            ks_resp = acc_client.post("/api/agent/ai-kill-switch", json={"disabled": True})
            assert ks_resp.status_code == 401
