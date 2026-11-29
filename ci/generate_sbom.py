"""Generate and validate a CycloneDX 1.6 JSON SBOM from locked Python & npm inputs.

Never guesses versions or reads an unpinned environment: reads ``requirements.lock``
and ``frontend/package-lock.json`` directly so CI and releases stay deterministic.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

LOCK_LINE = re.compile(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+)(?:\s*;.*)?$")
HASH_ENTRY = re.compile(r"--hash=sha256:([0-9a-f]{64})")


def parse_python_lock(lock_path: Path) -> list[dict]:
    """Parse ``pip --require-hashes`` style lockfile entries into components."""
    components: list[dict] = []
    current_name: str | None = None
    current_version: str | None = None
    current_hashes: list[str] = []

    def _flush() -> None:
        if current_name and current_version:
            comp: dict = {
                "type": "library",
                "name": current_name,
                "version": current_version,
                "purl": f"pkg:pypi/{current_name.lower()}@{current_version}",
                "scope": "required",
                "properties": [{"name": "clashbolt:ecosystem", "value": "pypi"}],
            }
            if current_hashes:
                comp["hashes"] = [{"alg": "SHA-256", "content": h} for h in sorted(current_hashes)]
            components.append(comp)

    for raw in lock_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        continued = line.endswith("\\")
        clean = line.rstrip("\\").strip()
        hashes = HASH_ENTRY.findall(clean)
        without_hashes = HASH_ENTRY.sub("", clean).strip()
        if without_hashes:
            if current_name is not None:
                _flush()
                current_hashes = []
            match = LOCK_LINE.match(without_hashes)
            if not match:
                raise ValueError(f"Unpinned or invalid lockfile requirement: {raw}")
            current_name, current_version = match.group(1), match.group(2)
            current_hashes.extend(hashes)
        else:
            current_hashes.extend(hashes)
        if not continued and current_name is not None and not hashes:
            # Single-line pinned entry will still collect following --hash lines.
            pass
    _flush()
    return components


def parse_npm_lock(package_lock_path: Path) -> list[dict]:
    """Extract shipped production npm components from ``package-lock.json``."""
    data = json.loads(package_lock_path.read_text(encoding="utf-8"))
    packages = data.get("packages", {})
    components: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for rel_path, meta in sorted(packages.items()):
        if not rel_path.startswith("node_modules/") or meta.get("dev") is True:
            continue
        name = rel_path.split("node_modules/")[-1]
        version = meta.get("version")
        if not name or not isinstance(version, str):
            continue
        key = (name, version)
        if key in seen:
            continue
        seen.add(key)
        comp: dict = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:npm/{name}@{version}",
            "scope": "required",
            "properties": [{"name": "clashbolt:ecosystem", "value": "npm"}],
        }
        integrity = meta.get("integrity")
        if isinstance(integrity, str) and integrity:
            comp["properties"].append({"name": "clashbolt:integrity", "value": integrity})
        components.append(comp)
    return components


def build_sbom(
    requirements_lock: Path,
    package_lock: Path,
    *,
    project_version: str = "0.2.0",
) -> dict:
    """Build a CycloneDX 1.6 JSON document covering Python + npm runtime components."""
    py_components = parse_python_lock(requirements_lock)
    npm_components = parse_npm_lock(package_lock)
    components = sorted(
        [*py_components, *npm_components],
        key=lambda item: (item["purl"], item["version"]),
    )
    return {
        "$schema": "http://cyclonedx.org/schema/bom-1.6.schema.json",
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tools": {
                "components": [
                    {"type": "application", "name": "clashbolt-sbom-generator", "version": "1.0.0"}
                ]
            },
            "component": {
                "type": "application",
                "name": "clashbolt",
                "version": project_version,
                "licenses": [{"license": {"id": "MIT"}}],
            },
        },
        "components": components,
    }


def validate_sbom(sbom: dict, requirements_lock: Path, package_lock: Path) -> dict:
    """Fail if the SBOM omits any locked Python or production npm component."""
    if sbom.get("bomFormat") != "CycloneDX" or sbom.get("specVersion") != "1.6":
        raise ValueError("SBOM must use CycloneDX 1.6 JSON format")
    components = sbom.get("components")
    if not isinstance(components, list) or not components:
        raise ValueError("SBOM contains no components")
    present = {
        (item.get("name", "").lower(), item.get("version"))
        for item in components
        if isinstance(item, dict)
    }
    expected_py = parse_python_lock(requirements_lock)
    expected_npm = parse_npm_lock(package_lock)
    for expected in (*expected_py, *expected_npm):
        key = (expected["name"].lower(), expected["version"])
        if key not in present:
            raise ValueError(
                f"SBOM missing locked component: {expected['name']}=={expected['version']}"
            )
    return {
        "python_components": len(expected_py),
        "npm_components": len(expected_npm),
        "total_components": len(components),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate and verify ClashBolt CycloneDX 1.6 SBOM")
    parser.add_argument("--requirements-lock", type=Path, default=Path("requirements.lock"))
    parser.add_argument("--package-lock", type=Path, default=Path("frontend/package-lock.json"))
    parser.add_argument("--output", type=Path, default=Path("release/sbom.cdx.json"))
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)

    if args.verify_only:
        sbom = json.loads(args.output.read_text(encoding="utf-8"))
        summary = validate_sbom(sbom, args.requirements_lock, args.package_lock)
        sha = hashlib.sha256(args.output.read_bytes()).hexdigest()
        print(json.dumps({**summary, "sbom_sha256": sha}, sort_keys=True))
        return 0

    sbom = build_sbom(args.requirements_lock, args.package_lock)
    summary = validate_sbom(sbom, args.requirements_lock, args.package_lock)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(sbom, sort_keys=True, indent=2) + "\n"
    args.output.write_text(encoded, encoding="utf-8")
    sha = hashlib.sha256(args.output.read_bytes()).hexdigest()
    print(json.dumps({**summary, "sbom_sha256": sha, "output": str(args.output)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
