"""Install the built wheel in a clean temporary venv and smoke-test live HTTP endpoints."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _venv_python(root: Path) -> Path:
    if os.name == "nt":
        return root / "Scripts" / "python.exe"
    return root / "bin" / "python"


def run_clean_install_check(wheel: Path, frontend_dist: Path, transcript_out: Path | None = None) -> dict:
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
        subprocess.run([str(py), "-m", "pip", "install", "--quiet", "--no-cache-dir", str(wheel)], check=True)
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
            [str(py), "-m", "uvicorn", "clashbolt.api:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=tmp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 20.0
            ready_ok = False
            while time.monotonic() < deadline:
                try:
                    health = httpx.get(f"{base}/api/health", timeout=2.0)
                    if health.status_code == 200:
                        ready = httpx.get(f"{base}/api/ready", timeout=2.0)
                        if ready.status_code == 200:
                            ready_ok = True
                            break
                except httpx.HTTPError:
                    time.sleep(0.25)
            if not ready_ok:
                stderr = proc.stderr.read() if proc.stderr else ""
                raise RuntimeError(f"Clean-install server failed health/readiness check: {stderr}")
            steps.append({"step": "health_and_ready", "status": "ok"})

            index = httpx.get(f"{base}/", timeout=5.0)
            if index.status_code != 200 or "content-security-policy" not in {
                k.lower() for k in index.headers
            }:
                raise RuntimeError("Built UI or CSP header missing in clean-install run")
            steps.append({"step": "ui_and_csp_headers", "status": "ok"})

            unauth = httpx.post(
                f"{base}/api/experiments",
                json={"variant": "racy", "schedule": "overlap"},
                timeout=5.0,
            )
            if unauth.status_code not in (401, 403):
                raise RuntimeError(f"Unauthenticated private request was not refused: {unauth.status_code}")
            steps.append({"step": "refuse_unauthenticated", "http_status": unauth.status_code})

            sess = httpx.post(
                f"{base}/api/session",
                headers={"X-Operator-Token": env["CLASHBOLT_OPERATOR_TOKEN"]},
                timeout=5.0,
            )
            sess.raise_for_status()
            exp = httpx.post(
                f"{base}/api/experiments",
                json={"variant": "racy", "schedule": "overlap"},
                headers={"X-Operator-Token": env["CLASHBOLT_OPERATOR_TOKEN"]},
                cookies=sess.cookies,
                timeout=5.0,
            )
            exp.raise_for_status()
            body = exp.json()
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
    parser = argparse.ArgumentParser(description="Clean-venv wheel install and HTTP smoke verification")
    parser.add_argument("wheel", type=Path)
    parser.add_argument("frontend_dist", type=Path)
    parser.add_argument("--transcript-out", type=Path)
    args = parser.parse_args(argv)
    report = run_clean_install_check(args.wheel, args.frontend_dist, args.transcript_out)
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
