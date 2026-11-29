"""Adversarial supply-chain and licensing tests (SBOM, provenance, hash locks, release decision)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from ci.generate_sbom import build_sbom, validate_sbom
from ci.provenance import build_provenance, verify_provenance
from ci.release_decision import emit_release_decision

ROOT = Path(__file__).resolve().parents[2]


def test_license_spdx_consistency_across_repo_and_packages():
    assert (ROOT / "LICENSE").is_file()
    assert (ROOT / "SECURITY.md").is_file()
    assert (ROOT / "CHANGELOG.md").is_file()
    assert (ROOT / "docs/SUPPORT_POLICY.md").is_file()
    assert (ROOT / "docs/PLATFORM_MATRIX.md").is_file()
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = "MIT"' in pyproject
    assert 'requires-python = ">=3.11,<3.15"' in pyproject
    pkg_json = json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8"))
    assert pkg_json.get("license") == "MIT"


def test_platform_matrix_matches_ci_workflow():
    workflow = yaml.load(
        (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )
    py_versions = workflow["jobs"]["compatibility"]["strategy"]["matrix"]["python-version"]
    assert py_versions == ["3.11", "3.13"]
    matrix_doc = (ROOT / "docs/PLATFORM_MATRIX.md").read_text(encoding="utf-8")
    for required_token in ("3.11", "3.12", "3.13", "PostgreSQL", "Node", "22", "Ubuntu"):
        assert required_token in matrix_doc


def test_cyclonedx_sbom_covers_all_locked_runtime_packages_and_rejects_omission(tmp_path):
    sbom = build_sbom(ROOT / "requirements.lock", ROOT / "frontend/package-lock.json")
    summary = validate_sbom(sbom, ROOT / "requirements.lock", ROOT / "frontend/package-lock.json")
    assert summary["python_components"] >= 18
    assert summary["npm_components"] >= 2

    broken = json.loads(json.dumps(sbom))
    broken["components"].pop()
    with pytest.raises(ValueError, match="missing locked component"):
        validate_sbom(broken, ROOT / "requirements.lock", ROOT / "frontend/package-lock.json")


def test_provenance_verify_rejects_tampered_artifact_or_commit(tmp_path):
    art = tmp_path / "clashbolt-0.2.0-py3-none-any.whl"
    art.write_bytes(b"synthetic-wheel-bytes")
    commit = "a" * 40
    prov = build_provenance(
        repository="https://github.com/yashaskn8/ClashBolt",
        source_commit=commit,
        workflow="https://github.com/yashaskn8/ClashBolt/.github/workflows/ci.yml@refs/heads/main",
        artifacts=[art],
    )
    ok = verify_provenance(prov, artifacts=[art], expected_commit=commit)
    assert ok["verified_commit"] == commit

    art.write_bytes(b"tampered-wheel-bytes")
    with pytest.raises(ValueError, match="digest mismatch"):
        verify_provenance(prov, artifacts=[art], expected_commit=commit)


def test_release_decision_requires_commit_digests_and_non_stale_evidence():
    ok = emit_release_decision(
        source_commit="a" * 40,
        wheel_sha256="b" * 64,
        sdist_sha256="c" * 64,
        sbom_sha256="d" * 64,
        provenance_sha256="e" * 64,
    )
    assert ok["decision"] == "CANDIDATE_QUALIFIED"
    assert ok["external_production_certified"] is False

    for kwargs in (
        {"source_commit": None},
        {"source_commit": "main"},
        {"wheel_sha256": None},
        {"sbom_sha256": "not-sha"},
        {"traceability_status": {"stale_tracks": ["B1"]}},
    ):
        base = {
            "source_commit": "a" * 40,
            "wheel_sha256": "b" * 64,
            "sdist_sha256": "c" * 64,
            "sbom_sha256": "d" * 64,
            "provenance_sha256": "e" * 64,
        }
        base.update(kwargs)
        with pytest.raises(ValueError):
            emit_release_decision(**base)


def test_tampered_lockfile_hash_fails_pip_require_hashes(tmp_path):
    tampered = tmp_path / "tampered.lock"
    lines = []
    for ln in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        lines.append(ln)
        if not ln.endswith("\\"):
            break
    tampered_lines = [
        "--hash=sha256:" + ("0" * 64) + (" \\" if ln.endswith("\\") else "")
        if "--hash=sha256:" in ln
        else ln
        for ln in lines
    ]
    tampered.write_text("\n".join(tampered_lines) + "\n", encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed",
            "--no-cache-dir", "--require-hashes", "--no-deps", "-r", str(tampered),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
