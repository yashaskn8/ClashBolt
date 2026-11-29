"""Measure single-host loopback SLOs against live FastAPI + local PostgreSQL."""

from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from clashbolt.policy import Policy  # noqa: E402
from clashbolt.store import Ledger  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _percentile_ms(samples_ms: list[float], pct: float) -> float:
    ordered = sorted(samples_ms)
    if not ordered:
        return 0.0
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 3)


def _request_once(
    port: int,
    path: str,
    method: str = "GET",
    body: bytes | None = None,
    operator_token: str | None = None,
    conn: http.client.HTTPConnection | None = None,
) -> tuple[int, float, bytes]:
    headers = {"Accept": "application/json", "Connection": "keep-alive"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if operator_token:
        headers["X-Operator-Token"] = operator_token
    t0 = time.perf_counter()
    owned = conn is None
    client = conn or http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        client.request(method, path, body=body, headers=headers)
        resp = client.getresponse()
        payload = resp.read()
        status = resp.status
    finally:
        if owned:
            client.close()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return status, elapsed_ms, payload


def measure_endpoints(
    port: int, *, oracle_id: str, operator_token: str, reads: int = 120, cancels: int = 20
) -> dict:
    """Measure availability and p50/p95 latency across declared single-host SLOs."""
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        # Warm up connection pool and FastAPI routes.
        for path in ("/api/health", "/api/ready", "/api/catalog", "/api/runs", "/api/operations"):
            _request_once(port, path, operator_token=operator_token, conn=client)

        read_metrics: dict[str, dict] = {}
        for path in ("/api/health", "/api/ready", "/api/catalog", "/api/runs", "/api/operations"):
            latencies: list[float] = []
            non_5xx = 0
            for _ in range(reads):
                status, elapsed_ms, _ = _request_once(
                    port, path, operator_token=operator_token, conn=client
                )
                latencies.append(elapsed_ms)
                if status < 500:
                    non_5xx += 1
            read_metrics[path] = {
                "requests": reads,
                "non_5xx": non_5xx,
                "availability_pct": round((non_5xx / reads) * 100.0, 3),
                "p50_ms": _percentile_ms(latencies, 50.0),
                "p95_ms": _percentile_ms(latencies, 95.0),
                "max_ms": round(max(latencies), 3),
            }

        cancel_latencies: list[float] = []
        cancel_non_5xx = 0
        for _ in range(cancels):
            status_c, _, raw_run = _request_once(
                port,
                "/api/runs",
                method="POST",
                operator_token=operator_token,
                body=json.dumps(
                    {
                        "client_key": f"slo-{uuid4().hex}",
                        "variant": "racy",
                        "schedule": "overlap",
                        "approved_oracle_id": oracle_id,
                    }
                ).encode("utf-8"),
                conn=client,
            )
            if status_c >= 400:
                raise RuntimeError(f"Run create failed with {status_c}: {raw_run!r}")
            run_doc = json.loads(raw_run.decode("utf-8"))
            run_id = run_doc["run_id"]
            version = int(run_doc.get("run_version", run_doc.get("version", 1)))
            status, elapsed_ms, _ = _request_once(
                port,
                f"/api/runs/{run_id}/cancel",
                method="POST",
                operator_token=operator_token,
                body=json.dumps({"expected_run_version": version}).encode("utf-8"),
                conn=client,
            )
            cancel_latencies.append(elapsed_ms)
            if status < 500:
                cancel_non_5xx += 1
    finally:
        client.close()

    return {
        "measured_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "SINGLE_HOST_LOOPBACK_ONLY",
        "base_url": f"http://127.0.0.1:{port}",
        "read_endpoints": read_metrics,
        "cancel_command": {
            "requests": cancels,
            "non_5xx": cancel_non_5xx,
            "availability_pct": round((cancel_non_5xx / cancels) * 100.0, 3),
            "p50_ms": _percentile_ms(cancel_latencies, 50.0),
            "p95_ms": _percentile_ms(cancel_latencies, 95.0),
            "max_ms": round(max(cancel_latencies), 3),
        },
        "slo_targets_met": (
            all(m["availability_pct"] >= 99.9 for m in read_metrics.values())
            and all(read_metrics[p]["p95_ms"] <= 50.0 for p in ("/api/health", "/api/catalog"))
            and all(
                read_metrics[p]["p95_ms"] <= 250.0
                for p in ("/api/ready", "/api/runs", "/api/operations")
            )
            and _percentile_ms(cancel_latencies, 95.0) <= 250.0
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure single-host ClashBolt SLOs")
    parser.add_argument("--dsn", default=os.getenv("CLASHBOLT_TEST_DATABASE_URL", ""))
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "docs/reports/slo_measurement.json",
    )
    args = parser.parse_args()
    if not args.dsn:
        raise SystemExit("Set --dsn or CLASHBOLT_TEST_DATABASE_URL")

    ledger = Ledger(args.dsn)
    ledger.migrate()
    policy = Policy(args.dsn)
    policy.migrate()
    proposal = policy.propose("slo-benchmark")
    approved = policy.approve(
        UUID(str(proposal["id"])),
        expected_hash=proposal["rule_hash"],
        reviewer="slo-reviewer",
    )

    port = _free_port()
    operator_token = "slo-benchmark-op-token"
    env = os.environ.copy()
    env["CLASHBOLT_DATABASE_URL"] = args.dsn
    env["CLASHBOLT_ACCESS_MODE"] = "local"
    env["CLASHBOLT_OPERATOR_TOKEN"] = operator_token
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        log_path = Path(tmp) / "uvicorn.log"
        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "clashbolt.server",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                ],
                cwd=str(ROOT),
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 20.0
                while time.monotonic() < deadline:
                    try:
                        status, _, _ = _request_once(port, "/api/ready")
                        if status == 200:
                            break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError(log_path.read_text(encoding="utf-8", errors="replace"))
                report = measure_endpoints(
                    port, oracle_id=str(approved["id"]), operator_token=operator_token
                )
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["slo_targets_met"] else 1


if __name__ == "__main__":
    sys.exit(main())
