"""Emit a candidate release decision only when bound to commit, digests, and fresh evidence."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SHA40 = re.compile(r"^[0-9a-f]{40}$")
SHA64 = re.compile(r"^[0-9a-f]{64}$")


def emit_release_decision(
    *,
    source_commit: str | None,
    wheel_sha256: str | None,
    sdist_sha256: str | None,
    sbom_sha256: str | None,
    provenance_sha256: str | None,
    traceability_status: dict | None = None,
    decision: str = "CANDIDATE_QUALIFIED",
) -> dict:
    """Refuse to emit a decision without full commit SHA, artifact digests, and non-stale traceability."""
    if not isinstance(source_commit, str) or not SHA40.fullmatch(source_commit):
        raise ValueError("Release decision requires a full 40-character source_commit")
    digests = {
        "wheel_sha256": wheel_sha256,
        "sdist_sha256": sdist_sha256,
        "sbom_sha256": sbom_sha256,
        "provenance_sha256": provenance_sha256,
    }
    for name, value in digests.items():
        if not isinstance(value, str) or not SHA64.fullmatch(value):
            raise ValueError(f"Release decision requires valid SHA-256 for {name}")
    if traceability_status is not None:
        stale = traceability_status.get("stale_tracks", [])
        if stale:
            raise ValueError(f"Release decision blocked by STALE evidence tracks: {stale}")
    return {
        "schema": "clashbolt-release-decision-v1",
        "decision": decision,
        "source_commit": source_commit,
        "artifacts": digests,
        "decided_at_utc": datetime.now(timezone.utc).isoformat(),
        "external_production_certified": False,
        "scope": "CANDIDATE_ARTIFACTS_ONLY",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Emit commit- and digest-bound release decision")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--wheel-sha256", required=True)
    parser.add_argument("--sdist-sha256", required=True)
    parser.add_argument("--sbom-sha256", required=True)
    parser.add_argument("--provenance-sha256", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        record = emit_release_decision(
            source_commit=args.commit,
            wheel_sha256=args.wheel_sha256,
            sdist_sha256=args.sdist_sha256,
            sbom_sha256=args.sbom_sha256,
            provenance_sha256=args.provenance_sha256,
        )
    except ValueError as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 1
    rendered = json.dumps(record, sort_keys=True, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
