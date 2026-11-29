"""Deterministic targeted mutation testing on auth, fencing, approval, and oracle predicates."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class MutantSpec:
    mutant_id: str
    category: str
    rel_path: str
    target: str
    replacement: str
    pytest_args: tuple[str, ...]


MUTANTS: tuple[MutantSpec, ...] = (
    MutantSpec(
        mutant_id="MUT-AUTH-OPERATOR-DIGEST",
        category="authorization",
        rel_path="backend/clashbolt/routes_policy.py",
        target="if not hmac.compare_digest(configured, x_operator_token):",
        replacement="if hmac.compare_digest(configured, x_operator_token):",
        pytest_args=("backend/tests/test_routes_policy.py", "-q"),
    ),
    MutantSpec(
        mutant_id="MUT-AUTH-REVIEWER-SAME-SECRET",
        category="authorization",
        rel_path="backend/clashbolt/routes_policy.py",
        target='if not reviewer_token or configured == os.getenv("CLASHBOLT_OPERATOR_TOKEN"):',
        replacement="if not reviewer_token:",
        pytest_args=("backend/tests/test_routes_policy.py", "-q"),
    ),
    MutantSpec(
        mutant_id="MUT-ORACLE-UPPER-BOUND",
        category="oracle",
        rel_path="backend/clashbolt/experiment.py",
        target=(
            'return "PASS" if confirmed <= initial and remaining == initial - confirmed else "FAIL"'
        ),
        replacement=(
            'return "PASS" if confirmed <= initial or remaining == initial - confirmed else "FAIL"'
        ),
        pytest_args=(
            "backend/tests/test_experiment.py", "backend/tests/test_oracle_workshop.py", "-q",
        ),
    ),
    MutantSpec(
        mutant_id="MUT-ORACLE-NEGATIVE-GUARD",
        category="oracle",
        rel_path="backend/clashbolt/experiment.py",
        target="if min(initial, remaining, confirmed) < 0:",
        replacement="if False:",
        pytest_args=(
            "backend/tests/test_experiment.py", "backend/tests/test_property_invariants.py", "-q",
        ),
    ),
    MutantSpec(
        mutant_id="MUT-WITNESS-COMPLETE-CHECK",
        category="oracle",
        rel_path="backend/clashbolt/experiment.py",
        target="if not complete or not state:",
        replacement="if not state:",
        pytest_args=(
            "backend/tests/test_witness.py", "backend/tests/test_property_invariants.py", "-q",
        ),
    ),
    MutantSpec(
        mutant_id="MUT-ORACLE-APPROVAL-HASH-BIND",
        category="approval",
        rel_path="backend/clashbolt/policy.py",
        target='or expected_hash != row["rule_hash"]',
        replacement="or False",
        pytest_args=(
            "backend/tests/test_policy.py",
            "-k",
            "test_exact_version_review_and_self_approval_denied",
            "-q",
        ),
    ),
    MutantSpec(
        mutant_id="MUT-FENCING-RENEW-PREDICATE",
        category="fencing",
        rel_path="backend/clashbolt/store.py",
        target="AND lease_generation = %s",
        replacement="AND lease_generation >= 0",
        pytest_args=("backend/tests/test_architecture_evolution.py", "-k", "renew", "-q"),
    ),
    MutantSpec(
        mutant_id="MUT-FENCING-FINISH-GENERATION",
        category="fencing",
        rel_path="backend/clashbolt/store.py",
        target='or current["lease_generation"] != generation',
        replacement="or False",
        pytest_args=(
            "backend/tests/test_store.py", "-k", "test_expired_generation_is_fenced", "-q",
        ),
    ),
)


def apply_mutant(source_root: Path, temp_pkg_root: Path, spec: MutantSpec) -> Path:
    """Copy ``backend/clashbolt`` into a clean temporary dir and apply exactly one mutation."""
    src_pkg = source_root / "backend" / "clashbolt"
    dst_pkg = temp_pkg_root / "clashbolt"
    if dst_pkg.exists():
        shutil.rmtree(dst_pkg)
    shutil.copytree(src_pkg, dst_pkg)
    rel_in_pkg = Path(spec.rel_path).relative_to("backend/clashbolt")
    target_file = dst_pkg / rel_in_pkg
    content = target_file.read_text(encoding="utf-8")
    if spec.target not in content:
        raise ValueError(f"Mutant target snippet missing in {spec.rel_path}: {spec.mutant_id}")
    mutated = content.replace(spec.target, spec.replacement, 1)
    target_file.write_text(mutated, encoding="utf-8")
    return temp_pkg_root


def run_mutations(*, execute: bool = True, out_path: Path | None = None) -> dict:
    """Execute or validate targeted security/oracle mutants without altering workspace files."""
    results: list[dict] = []
    for spec in MUTANTS:
        with tempfile.TemporaryDirectory(prefix=f"cb-mut-{spec.mutant_id}-") as tmp:
            pkg_root = apply_mutant(ROOT, Path(tmp), spec)
            if not execute:
                results.append(
                    {"id": spec.mutant_id, "category": spec.category, "status": "PREPARED"}
                )
                continue
            env = os.environ.copy()
            env["PYTHONPATH"] = str(pkg_root)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-o",
                    f"pythonpath={pkg_root}",
                    "--maxfail=1",
                    *spec.pytest_args,
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 5:
                raise ValueError(f"Mutation test selector matched zero tests: {spec.mutant_id}")
            killed = proc.returncode != 0
            results.append({
                "id": spec.mutant_id,
                "category": spec.category,
                "status": "KILLED" if killed else "SURVIVED",
                "returncode": proc.returncode,
            })
    killed_count = sum(1 for r in results if r["status"] == "KILLED")
    survived = [r["id"] for r in results if r["status"] == "SURVIVED"]
    score = round(100.0 * killed_count / len(results), 2) if results else 0.0
    report = {
        "schema": "clashbolt-mutation-report-v1",
        "total_mutants": len(results),
        "killed": killed_count if execute else None,
        "survived": survived,
        "mutation_score_pct": score if execute else None,
        "results": results,
    }
    if out_path is not None and execute:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if survived:
        raise ValueError(f"Surviving security/oracle mutants detected: {survived}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run targeted security/oracle mutation checks")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("docs/reports/mutation_report.json"))
    args = parser.parse_args(argv)
    report = run_mutations(execute=not args.prepare_only, out_path=args.output)
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
