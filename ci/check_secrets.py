"""Scan all git-tracked files for leaked credentials, private keys, or .env files."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

SKIP_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2",
    ".ttf", ".eot", ".pdf", ".zip", ".whl", ".gz",
})

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA|EC|DSA|OPENSSH|PGP|PRIVATE) KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[A-Z0-9]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{70,}\b")),
    ("api_sk_token", re.compile(r"\bsk-[A-Za-z0-9]{32,}\b")),
    ("canary_secret", re.compile(r"CANARY_SECRET_[A-Za-z0-9_]{8,}")),
)


def scan_texts(files: dict[str, str]) -> list[dict]:
    """Return findings for tracked .env files or secret-pattern matches."""
    findings: list[dict] = []
    for rel_path, content in sorted(files.items()):
        name = Path(rel_path).name
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            findings.append({"path": rel_path, "line": 1, "rule": "tracked_env_file"})
        for line_no, line in enumerate(content.splitlines(), 1):
            for rule, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append({"path": rel_path, "line": line_no, "rule": rule})
    return findings


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    raw_tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    files: dict[str, str] = {}
    for entry in raw_tracked.decode("utf-8", errors="replace").split("\0"):
        if not entry:
            continue
        p = root / entry
        if not p.is_file() or p.suffix.lower() in SKIP_EXTENSIONS:
            continue
        files[entry] = p.read_text(encoding="utf-8", errors="replace")
    findings = scan_texts(files)
    if findings:
        print(json.dumps({"findings": findings}, sort_keys=True), file=sys.stderr)
        return 1
    print(json.dumps({"scanned_files": len(files), "findings": 0}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
