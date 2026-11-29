"""Generate and offline-verify SLSA v1.0 / in-toto provenance attestations."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SHA40 = re.compile(r"^[0-9a-f]{40}$")
SHA64 = re.compile(r"^[0-9a-f]{64}$")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def build_provenance(
    *,
    repository: str,
    source_commit: str,
    workflow: str,
    artifacts: list[Path],
) -> dict:
    """Create a SLSA v1.0 provenance statement bound to commit and artifact SHA-256s."""
    if not repository.strip():
        raise ValueError("Repository URI is required")
    if not SHA40.fullmatch(source_commit):
        raise ValueError("A full 40-character hexadecimal source commit is required")
    if not artifacts:
        raise ValueError("At least one artifact must be attested")
    subjects = []
    for artifact in artifacts:
        if not artifact.is_file():
            raise ValueError(f"Missing artifact to attest: {artifact}")
        subjects.append({
            "name": artifact.name,
            "digest": {"sha256": _file_sha256(artifact)},
        })
    return {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": subjects,
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": "https://clashbolt.local/github-actions/release-candidate/v1",
                "externalParameters": {
                    "repository": repository,
                    "ref": "refs/heads/main",
                    "workflow": workflow,
                },
                "resolvedDependencies": [
                    {
                        "uri": f"git+{repository}@{source_commit}",
                        "digest": {"gitCommit": source_commit},
                    }
                ],
            },
            "runDetails": {
                "builder": {"id": workflow},
                "metadata": {"startedOn": datetime.now(timezone.utc).isoformat()},
            },
        },
    }


def verify_provenance(
    provenance: dict,
    *,
    artifacts: list[Path],
    expected_commit: str | None = None,
) -> dict:
    """Verify an in-toto provenance statement offline against actual artifacts."""
    if provenance.get("_type") != "https://in-toto.io/Statement/v1":
        raise ValueError("Unexpected provenance statement type")
    if provenance.get("predicateType") != "https://slsa.dev/provenance/v1":
        raise ValueError("Unexpected provenance predicateType")
    deps = (
        provenance.get("predicate", {})
        .get("buildDefinition", {})
        .get("resolvedDependencies", [])
    )
    if not deps or not isinstance(deps[0], dict):
        raise ValueError("Provenance missing resolvedDependencies")
    commit = deps[0].get("digest", {}).get("gitCommit", "")
    if not SHA40.fullmatch(commit):
        raise ValueError("Provenance missing valid 40-char gitCommit")
    if expected_commit is not None and commit != expected_commit:
        raise ValueError(f"Provenance commit mismatch: {commit} != {expected_commit}")

    subjects = {
        item.get("name"): item.get("digest", {}).get("sha256")
        for item in provenance.get("subject", [])
        if isinstance(item, dict)
    }
    verified: list[str] = []
    for artifact in artifacts:
        if not artifact.is_file():
            raise ValueError(f"Missing artifact for verification: {artifact}")
        expected_sha = subjects.get(artifact.name)
        if not isinstance(expected_sha, str) or not SHA64.fullmatch(expected_sha):
            raise ValueError(f"Provenance missing subject digest for {artifact.name}")
        actual_sha = _file_sha256(artifact)
        if actual_sha != expected_sha:
            raise ValueError(f"Provenance digest mismatch for {artifact.name}")
        verified.append(artifact.name)
    if not verified:
        raise ValueError("No artifacts supplied for provenance verification")
    return {"verified_commit": commit, "verified_artifacts": verified}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or verify ClashBolt build provenance")
    sub = parser.add_subparsers(dest="cmd", required=True)

    gen = sub.add_parser("generate")
    gen.add_argument("--repository", required=True)
    gen.add_argument("--commit", required=True)
    gen.add_argument("--workflow", required=True)
    gen.add_argument("--output", type=Path, required=True)
    gen.add_argument("artifacts", nargs="+", type=Path)

    ver = sub.add_parser("verify")
    ver.add_argument("--provenance", type=Path, required=True)
    ver.add_argument("--commit")
    ver.add_argument("artifacts", nargs="+", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "generate":
            doc = build_provenance(
                repository=args.repository,
                source_commit=args.commit,
                workflow=args.workflow,
                artifacts=args.artifacts,
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            rendered = json.dumps(doc, sort_keys=True, indent=2) + "\n"
            args.output.write_text(rendered, encoding="utf-8")
            sha = _file_sha256(args.output)
            print(
                json.dumps(
                    {"provenance_sha256": sha, "subjects": len(doc["subject"])},
                    sort_keys=True,
                )
            )
            return 0
        doc = json.loads(args.provenance.read_text(encoding="utf-8"))
        summary = verify_provenance(doc, artifacts=args.artifacts, expected_commit=args.commit)
        print(json.dumps(summary, sort_keys=True))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
