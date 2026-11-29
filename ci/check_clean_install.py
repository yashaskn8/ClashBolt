"""Install the built wheel in a clean temporary venv and smoke-test live HTTP endpoints."""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _venv_python(root: Path) -> Path:
    if os.name == "nt":
        return root / "Scripts" / "python.exe"
    return root / "bin" / "python"


def _http_call(
    opener: urllib.request.OpenerDirector,
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, str], bytes]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = dict(headers or {})
    if payload is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:  # noqa: S310
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()


def run_clean_install_check(
    wheel: Path, frontend_dist: Path, transcript_out: Path | None = None
) -> dict:
    """Create a fresh venv, install the built wheel, serve built UI, and run smoke checks."""
    if not wheel.is_file() or wheel.suffix != ".whl":
        raise ValueError("Built .whl artifact is required")
    if not (frontend_dist / "index.html").is_file():
        raise ValueError("Built frontend/dist/index.html is required")

    steps: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="clashbolt-clean-") as tmp:
        venv_dir = Path(tmp) / "venv"
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
        py = _venv_python(venv_dir)
        subprocess.run(
            [str(py), "-m", "pip", "install", "--quiet", "--no-cache-dir", str(wheel)],
            check=True,
        )
        subprocess.run([str(py), "-m", "pip", "check"], check=True)
        steps.append({"step": "install_wheel_and_pip_check", "status": "ok"})

        port = _free_port()
        env = os.environ.copy()
        env.pop("CLASHBOLT_DATABASE_URL", None)
        env["CLASHBOLT_FRONTEND_DIST"] = str(frontend_dist.resolve())
        env["CLASHBOLT_ACCESS_MODE"] = "private"
        env["CLASHBOLT_OPERATOR_TOKEN"] = "clean-install-smoke-operator-token-000"
        env["CLASHBOLT_REVIEWER_TOKEN"] = "clean-install-smoke-reviewer-token-000"

        proc = subprocess.Popen(
            [
                str(py), "-m", "uvicorn", "clashbolt.api:app",
                "--host", "127.0.0.1", "--port", str(port),
            ],
            cwd=tmp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 20.0
            ready_ok = False
            while time.monotonic() < deadline:
                try:
                    h_code, _, _ = _http_call(opener, f"{base}/api/health", timeout=2.0)
                    if h_code == 200:
                        r_code, _, _ = _http_call(opener, f"{base}/api/ready", timeout=2.0)
                        if r_code == 200:
                            ready_ok = True
                            break
                except (urllib.error.URLError, OSError):
                    time.sleep(0.25)
            if not ready_ok:
                stderr = proc.stderr.read() if proc.stderr else ""
                raise RuntimeError(f"Clean-install server failed health/readiness check: {stderr}")
            steps.append({"step": "health_and_ready", "status": "ok"})

            idx_code, idx_headers, _ = _http_call(opener, f"{base}/")
            if idx_code != 200 or "content-security-policy" not in idx_headers:
                raise RuntimeError("Built UI or CSP header missing in clean-install run")
            steps.append({"step": "ui_and_csp_headers", "status": "ok"})

            unauth_code, _, _ = _http_call(
                opener,
                f"{base}/api/experiments",
                method="POST",
                payload={"variant": "racy", "schedule": "overlap"},
            )
            if unauth_code not in (401, 403):
                raise RuntimeError(
                    f"Unauthenticated private request was not refused: {unauth_code}"
                )
            steps.append({"step": "refuse_unauthenticated", "http_status": unauth_code})

            sess_code, _, _ = _http_call(
                opener,
                f"{base}/api/session",
                method="POST",
                headers={"X-Operator-Token": env["CLASHBOLT_OPERATOR_TOKEN"]},
            )
            if sess_code != 200:
                raise RuntimeError(f"Session unlock failed: {sess_code}")
            exp_code, _, exp_bytes = _http_call(
                opener,
                f"{base}/api/experiments",
                method="POST",
                payload={"variant": "racy", "schedule": "overlap"},
                headers={"X-Operator-Token": env["CLASHBOLT_OPERATOR_TOKEN"]},
            )
            if exp_code != 201:
                raise RuntimeError(f"Authenticated experiment failed: {exp_code}")
            body = json.loads(exp_bytes.decode("utf-8"))
            if body["witness"]["verdict"] != "FAIL":
                raise RuntimeError(f"Unexpected synthetic experiment verdict: {body}")
            steps.append({
                "step": "authenticated_experiment_flow",
                "run_id": body["run_id"],
                "verdict": body["witness"]["verdict"],
            })
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    summary = {"wheel": wheel.name, "status": "CLEAN_INSTALL_VERIFIED", "steps": steps}
    if transcript_out is not None:
        transcript_out.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# Clean-Venv Wheel Install Verification Transcript",
            "",
            f"- Artifact: `{wheel.name}`",
            "- Mode: Clean `venv` + built `frontend/dist` + `CLASHBOLT_ACCESS_MODE=private`",
            "",
            "```json",
            json.dumps(summary, indent=2, sort_keys=True),
            "```",
            "",
        ]
        transcript_out.write_text("\n".join(lines), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Clean-venv wheel install and HTTP smoke verification"
    )
    parser.add_argument("wheel", type=Path)
    parser.add_argument("frontend_dist", type=Path)
    parser.add_argument("--transcript-out", type=Path)
    args = parser.parse_args(argv)
    report = run_clean_install_check(args.wheel, args.frontend_dist, args.transcript_out)
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
