import pytest
from clashbolt.api import create_app
from fastapi.testclient import TestClient


def test_catalog_and_witness_replay():
    with TestClient(create_app()) as client:
        catalog = client.get("/api/catalog").json()
        assert catalog["target_id"] == "synthetic-inventory"
        response = client.post("/api/experiments", json={"variant": "racy", "schedule": "overlap"})
        assert response.status_code == 201
        created = response.json()
        assert created["witness"]["verdict"] == "FAIL"
        run_id = created["run_id"]
        assert client.get(f"/api/experiments/{run_id}").status_code == 200
        replay = client.post(f"/api/experiments/{run_id}/replay")
        assert replay.status_code == 200
        assert replay.json()["replay_status"] == "REPRODUCED"
        assert client.get(f"/api/experiments/{run_id}").json()["replay_status"] == "REPRODUCED"


def test_closed_inputs_and_missing_runs():
    with TestClient(create_app()) as client:
        bad_target = client.post(
            "/api/experiments", json={"variant": "remote", "schedule": "overlap"}
        )
        bad_schedule = client.post(
            "/api/experiments", json={"variant": "racy", "schedule": "unknown"}
        )
        assert bad_target.status_code == 422
        assert bad_schedule.status_code == 422
        assert client.post(
            "/api/experiments",
            json={"variant": "racy", "schedule": "overlap", "url": "https://example.org"},
        ).status_code == 422
        assert client.get("/api/experiments/missing").status_code == 404
        assert client.post("/api/experiments/missing/replay").status_code == 404


def test_remote_direct_client_is_denied():
    with TestClient(create_app(), client=("198.51.100.23", 43111)) as client:
        assert client.get("/api/catalog").status_code == 403
        assert client.post(
            "/api/experiments", json={"variant": "racy", "schedule": "overlap"}
        ).status_code == 403



def test_private_mode_requires_operator_session_for_reads_and_writes(monkeypatch):
    from clashbolt.api import create_app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "private")
    monkeypatch.setenv("CLASHBOLT_OPERATOR_TOKEN", "local-private-secret")
    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
    with TestClient(create_app()) as client:
        assert client.get("/api/catalog").status_code == 200
        assert client.get("/api/experiments/fake").status_code == 401
        payload = {"variant": "racy", "schedule": "overlap"}
        assert client.post("/api/experiments", json=payload).status_code == 401
        assert client.post(
            "/api/session", headers={"X-Operator-Token": "wrong"}
        ).status_code == 403
        unlocked = client.post(
            "/api/session", headers={"X-Operator-Token": "local-private-secret"}
        )
        assert unlocked.status_code == 200
        assert "httponly" in unlocked.headers["set-cookie"].lower()
        assert client.post("/api/experiments", json=payload).status_code == 403
        accepted = client.post(
            "/api/experiments", json=payload,
            headers={"X-Operator-Token": "local-private-secret"},
        )
        assert accepted.status_code == 201
        assert client.get(
            f"/api/experiments/{accepted.json()['run_id']}"
        ).status_code == 200


def test_scratch_experiment_history_has_a_strict_bound():
    with TestClient(create_app()) as client:
        first = None
        latest = None
        for i in range(55):
            response = client.post(
                "/api/experiments", json={"variant": "locked", "schedule": "serial"}
            )
            assert response.status_code == 201
            if i == 0:
                first = response.json()["run_id"]
            latest = response.json()["run_id"]
        assert first is not None and latest is not None
        assert client.get(f"/api/experiments/{first}").status_code == 404
        assert client.get(f"/api/experiments/{latest}").status_code == 200


def test_volatile_readiness_reports_explicit_scope(monkeypatch):
    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "local")
    with TestClient(create_app()) as client:
        assert client.get("/api/health").status_code == 200
        response = client.get("/api/ready")
        assert response.status_code == 200
        assert response.json()["storage"] == "volatile-scratch-only"


def test_local_host_origin_and_private_data_cache_boundaries(monkeypatch):
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "local")
    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
    with TestClient(create_app()) as client:
        assert client.get(
            "/api/catalog", headers={"Host": "outside.example"}
        ).status_code == 403
        for invalid_host in (
            "person@localhost", "localhost/extra", "localhost:not-a-port",
            "127.0.0.1?bad=1",
        ):
            assert client.get(
                "/api/catalog", headers={"Host": invalid_host}
            ).status_code == 403
        data = {"variant": "racy", "schedule": "serial"}
        denied = client.post(
            "/api/experiments", json=data,
            headers={"Origin": "http://outside.example"},
        )
        assert denied.status_code == 403
        allowed = client.post(
            "/api/experiments", json=data,
            headers={"Origin": "http://127.0.0.1:5173"},
        )
        assert allowed.status_code == 201
        assert allowed.headers["cache-control"] == "no-store"
        assert allowed.headers["x-content-type-options"] == "nosniff"
        assert allowed.headers["referrer-policy"] == "no-referrer"



def test_opt_in_same_origin_react_build_is_static_and_api_remains_separate(
    monkeypatch, tmp_path,
):
    from clashbolt.api import create_app
    from fastapi.testclient import TestClient

    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "local")
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>ClashBolt</title>")
    (assets / "test.js").write_text("export const ready = true;")
    monkeypatch.setenv("CLASHBOLT_FRONTEND_DIST", str(dist))
    with TestClient(create_app()) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "ClashBolt" in page.text
        assert "default-src 'self'" in page.headers["content-security-policy"]
        payload = {"variant": "locked", "schedule": "serial"}
        denied = client.post(
            "/api/experiments", json=payload,
            headers={"Origin": "http://localhost:5173"},
        )
        assert denied.status_code == 403
        allowed = client.post(
            "/api/experiments", json=payload,
            headers={"Origin": "http://testserver"},
        )
        assert allowed.status_code == 201
        assert "access-control-allow-origin" not in allowed.headers
        script = client.get("/assets/test.js")
        assert script.status_code == 200
        assert "ready = true" in script.text
        health = client.get("/api/health")
        assert health.status_code == 200
        # In local mode without a database, Gap 6 graceful degradation
        # correctly reports "degraded" (database subsystem unavailable).
        assert health.json()["status"] in ("ok", "degraded")
    monkeypatch.setenv("CLASHBOLT_FRONTEND_DIST", str(tmp_path))
    with pytest.raises(ValueError, match="built Vite"):
        create_app()


@pytest.mark.parametrize("mode", ["local", "private"])
def test_legacy_modes_reject_named_account_routes_without_server_errors(monkeypatch, mode):
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", mode)
    monkeypatch.setenv("CLASHBOLT_OPERATOR_TOKEN", "private-synthetic-only-key")
    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
    with TestClient(create_app()) as client:
        headers = {"X-Operator-Token": "private-synthetic-only-key"}
        if mode == "private":
            assert client.post("/api/session", headers=headers).status_code == 200
        for path in ("/api/auth/me", "/api/auth/projects"):
            assert client.get(path).status_code == 404
        assert client.post("/api/auth/select-project", json={"project_id": "local"},
                           headers=headers).status_code == 404
        assert client.post("/api/auth/logout", headers=headers).status_code == 404
        assert client.post("/api/auth/login", json={
            "username": "synthetic.operator", "password": "local-boundary-password",
        }, headers=headers).status_code == 404


def test_unsupported_access_mode_stops_app_initialization(monkeypatch):
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "unrecognized")
    with pytest.raises(ValueError, match="Unsupported CLASHBOLT_ACCESS_MODE"):
        create_app()


def test_memory_only_mode_rejects_requests_for_the_durable_ledger(monkeypatch):
    monkeypatch.setenv("CLASHBOLT_ACCESS_MODE", "local")
    monkeypatch.delenv("CLASHBOLT_DATABASE_URL", raising=False)
    with TestClient(create_app()) as client:
        failure = client.get("/api/runs")
        assert failure.status_code == 503
        assert "CLASHBOLT_DATABASE_URL" in failure.json()["detail"]
