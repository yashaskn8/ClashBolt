"""Validate TITAN-20 traceability, atomic PDF register, schema, and evidence staleness."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

TRACKS = (
    {f"B{i}" for i in range(1, 8)}
    | {f"A{i}" for i in range(1, 8)}
    | {f"P{i}" for i in range(1, 6)}
    | {"S1"}
)
CI_STATES = {"CI_PENDING", "CI_FAILED", "VERIFIED", "PRODUCTION_READY"}
EVIDENCE_STATES = CI_STATES | {"LOCALLY_VERIFIED"}
ACCEPTED_STATES = {"VERIFIED", "PRODUCTION_READY"}
STATES = EVIDENCE_STATES | {"PENDING", "IN_PROGRESS", "BLOCKED", "STALE"}
SHA = re.compile(r"[a-f0-9]{40}\Z")
EXPECTED_PDF_SHA256 = "837c19630c25838164d3814c6ff03cedc5926d281bd886be1726aab446dba9b8"


def _valid_evidence(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    stage = item.get("stage", "VERIFIED")
    commit = item.get("commit")
    record = item.get("acceptance_record")
    if (
        not isinstance(stage, str)
        or stage not in EVIDENCE_STATES
        or not isinstance(commit, str)
        or not SHA.fullmatch(commit)
        or not isinstance(record, str)
        or not record.strip()
    ):
        return False
    covered = item.get("covered_paths")
    if covered is not None and (
        not isinstance(covered, list)
        or not covered
        or any(not isinstance(p, str) or not p.strip() for p in covered)
    ):
        return False
    if stage in CI_STATES:
        run_id = item.get("run_id")
        if type(run_id) is not int or run_id <= 0:
            return False
    if stage == "PRODUCTION_READY":
        acceptance = item.get("production_acceptance_record")
        return isinstance(acceptance, str) and bool(acceptance.strip())
    return True


def derive_status(row: dict, *, is_stale: bool = False) -> str:
    """Deterministically compute a parent track's status from evidence, blockers, and staleness."""
    if is_stale:
        return "STALE"
    evidence = row.get("evidence") or []
    blockers = row.get("blockers") or []
    if not evidence:
        return "BLOCKED" if blockers else "PENDING"
    last_stage = evidence[-1].get("stage", "VERIFIED")
    if blockers:
        allowed_with_blockers = ("LOCALLY_VERIFIED", "CI_PENDING", "CI_FAILED")
        if row.get("status") in allowed_with_blockers and last_stage == row.get("status"):
            return last_stage
        return "IN_PROGRESS"
    return last_stage


def _validate_atomic_children(row: dict) -> None:
    children = row.get("atomic_children")
    if children is None:
        return
    if not isinstance(children, list) or not children:
        raise ValueError(f"Empty atomic_children list: {row['id']}")
    seen_ids: set[str] = set()
    for child in children:
        if not isinstance(child, dict):
            raise ValueError(f"Invalid atomic child entry: {row['id']}")
        cid = child.get("id", "")
        scope_class = child.get("scope_class")
        cstatus = child.get("status")
        page = child.get("pdf_page")
        stmt = child.get("statement", "")
        if not cid or cid in seen_ids:
            raise ValueError(f"Missing or duplicate atomic child ID in {row['id']}: {cid}")
        seen_ids.add(cid)
        if scope_class not in ("LOCAL_VERIFIABLE", "EXTERNAL_GATED"):
            raise ValueError(f"Invalid scope_class in {cid}: {scope_class}")
        if (
            type(page) is not int
            or not 1 <= page <= 28
            or not isinstance(stmt, str)
            or not stmt.strip()
        ):
            raise ValueError(f"Invalid PDF citation or statement in {cid}")
        if scope_class == "LOCAL_VERIFIABLE":
            if cstatus not in ("LOCALLY_VERIFIED", "VERIFIED", "PENDING", "STALE"):
                raise ValueError(
                    f"Mixed-scope violation: {cid} cannot hold status {cstatus}"
                )
            if child.get("blocker"):
                raise ValueError(
                    f"Mixed-scope violation: {cid} has external blocker"
                )
            commit = child.get("evidence_commit")
            if cstatus in ("LOCALLY_VERIFIED", "VERIFIED") and (
                not isinstance(commit, str) or not SHA.fullmatch(commit)
            ):
                raise ValueError(f"Verified atomic child {cid} missing evidence_commit")
        else:
            blocker = child.get("blocker")
            if cstatus != "BLOCKED" or not isinstance(blocker, str) or not blocker.strip():
                raise ValueError(
                    f"Mixed-scope violation: EXTERNAL_GATED {cid} must be BLOCKED"
                )


def validate_atomic_register(register: dict) -> dict:
    """Validate INTERLEAVE_ATOMIC_REGISTER.json covers the PDF SHA-256 and all 20 tracks."""
    if register.get("source_pdf_sha256") != EXPECTED_PDF_SHA256:
        raise ValueError("Atomic register PDF SHA-256 mismatch")
    if set(register.get("parent_tracks", [])) != TRACKS:
        raise ValueError("Atomic register parent_tracks must equal all 20 TITAN-20 IDs")
    atoms = register.get("atoms", [])
    if not isinstance(atoms, list) or not atoms:
        raise ValueError("Atomic register has no atoms")
    by_parent: dict[str, int] = {track: 0 for track in TRACKS}
    seen: set[str] = set()
    for atom in atoms:
        aid = atom.get("atom_id")
        pid = atom.get("parent_id")
        page = atom.get("pdf_page")
        if (
            not isinstance(aid, str)
            or not aid
            or aid in seen
            or pid not in TRACKS
            or type(page) is not int
            or not 1 <= page <= 28
            or atom.get("scope_class") not in ("LOCAL_VERIFIABLE", "EXTERNAL_GATED")
            or not isinstance(atom.get("statement"), str)
            or not atom["statement"].strip()
            or not isinstance(atom.get("section"), str)
            or not atom["section"].strip()
        ):
            raise ValueError(f"Malformed atomic register statement: {atom}")
        seen.add(aid)
        by_parent[pid] += 1
    missing = [pid for pid, count in by_parent.items() if count == 0]
    if missing:
        raise ValueError(f"Atomic register missing page-cited atoms for tracks: {sorted(missing)}")
    return {"atom_count": len(atoms), "pdf_sha256": EXPECTED_PDF_SHA256}


def check_staleness(
    ledger: dict,
    *,
    path_last_commit: Callable[[str], str | None],
    is_ancestor: Callable[[str, str], bool],
) -> list[dict]:
    """Identify tracks whose latest evidence commit precedes a later commit on covered_paths."""
    stale: list[dict] = []
    for row in ledger["requirements"]:
        latest_passing = [
            item
            for item in row.get("evidence", [])
            if item.get("stage", "VERIFIED") in ("VERIFIED", "LOCALLY_VERIFIED", "PRODUCTION_READY")
            and item.get("covered_paths")
        ]
        if not latest_passing:
            continue
        newest = latest_passing[-1]
        ev_commit = newest["commit"]
        for path in newest["covered_paths"]:
            head_commit = path_last_commit(path)
            if head_commit and head_commit != ev_commit and is_ancestor(ev_commit, head_commit):
                stale.append({
                    "track": row["id"],
                    "evidence_commit": ev_commit,
                    "newer_commit": head_commit,
                    "changed_path": path,
                })
                break
    return stale


def validate(
    ledger: dict,
    tracked: set[str],
    *,
    schema: dict | None = None,
    stale_tracks: set[str] | None = None,
) -> dict[str, list[str]]:
    if schema is not None:
        import jsonschema

        try:
            jsonschema.validate(instance=ledger, schema=schema)
        except jsonschema.ValidationError as error:
            raise ValueError(f"Ledger failed JSON Schema validation: {error.message}") from error
    if ledger.get("revision") != "2026-11-03":
        raise ValueError("Unexpected specification revision")
    if not SHA.fullmatch(ledger.get("reviewed_head", "")):
        raise ValueError("Missing reviewed commit")
    baseline = ledger["last_successful_ci"]
    if not SHA.fullmatch(baseline.get("commit", "")) or (
        type(baseline.get("run_id")) is not int or baseline["run_id"] <= 0
    ):
        raise ValueError("Invalid CI baseline reference")
    rows = ledger["requirements"]
    ids = [row["id"] for row in rows]
    if len(ids) != len(TRACKS) or set(ids) != TRACKS:
        raise ValueError("Expected exactly the twenty TITAN-20 tracks")
    reverse: dict[str, list[str]] = {}
    dependencies: dict[str, list[str]] = {}
    stale_set = stale_tracks or set()
    for row in rows:
        track = row["id"]
        status = row["status"]
        if status not in STATES or not row["acceptance"].strip():
            raise ValueError(f"Invalid status or acceptance: {track}")
        if not row["pdf_pages"] or any(
            type(page) is not int or not 1 <= page <= 28 for page in row["pdf_pages"]
        ):
            raise ValueError(f"Invalid PDF references: {track}")
        deps = row["dependencies"]
        if len(deps) != len(set(deps)) or track in deps or not set(deps) <= TRACKS:
            raise ValueError(f"Invalid dependencies: {track}")
        dependencies[track] = deps
        if status in EVIDENCE_STATES:
            evidence = row["evidence"]
            if (
                (status in ACCEPTED_STATES and row["blockers"])
                or not isinstance(evidence, list)
                or not all(_valid_evidence(item) for item in evidence)
                or not any(item.get("stage", "VERIFIED") == status for item in evidence)
            ):
                raise ValueError(f"Unsubstantiated verification: {track}")
        if status == "BLOCKED" and not row["blockers"]:
            raise ValueError(f"Missing blocker: {track}")
        derived = derive_status(row, is_stale=track in stale_set)
        if status != derived:
            raise ValueError(
                f"Hand-edited status disagrees with evidence for {track}: {status} != {derived}"
            )
        _validate_atomic_children(row)
        for kind in ("code", "tests"):
            paths = row[kind]
            if not paths or len(paths) != len(set(paths)):
                raise ValueError(f"Missing or duplicate {kind} links: {track}")
            for path in paths:
                prefixes = (
                    ("backend/clashbolt/", "frontend/src/")
                    if kind == "code"
                    else ("backend/tests/", "frontend/e2e/", "ci/tests/")
                )
                if not path.startswith(prefixes) or path not in tracked:
                    raise ValueError(f"Untracked or misplaced {kind} link: {track}: {path}")
                reverse.setdefault(path, []).append(track)
    try:
        TopologicalSorter(dependencies).prepare()
    except CycleError as error:
        cycle = " -> ".join(error.args[1])
        raise ValueError(f"Cyclic TITAN-20 dependencies: {cycle}") from error
    return {path: sorted(ids) for path, ids in sorted(reverse.items())}


def render_markdown(ledger: dict) -> str:
    ci = ledger["last_successful_ci"]
    lines = [
        "# TITAN-20 Traceability View (Generated)",
        "",
        f"Reviewed head: `{ledger['reviewed_head']}`  ",
        f"Last verified CI run: `{ci['run_id']}` at `{ci['commit']}`",
        "",
        "| ID | Title | Derived Status | Local Atoms | External Atoms | PDF Pages |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in ledger["requirements"]:
        children = row.get("atomic_children", [])
        local_n = sum(1 for c in children if c.get("scope_class") == "LOCAL_VERIFIABLE")
        ext_n = sum(1 for c in children if c.get("scope_class") == "EXTERNAL_GATED")
        pages = ", ".join(str(p) for p in row["pdf_pages"])
        lines.append(
            f"| {row['id']} | {row['title']} | `{row['status']}` | {local_n} | {ext_n} | {pages} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Validate TITAN-20 traceability ledger")
    parser.add_argument("--render-md", action="store_true")
    parser.add_argument("--check-staleness", action="store_true")
    raw_argv = [] if argv is None and "pytest" in sys.modules else argv
    args = parser.parse_args(raw_argv)

    root = Path(__file__).resolve().parents[1]
    tracked = set(
        subprocess.check_output(["git", "ls-files", "-z"], cwd=root, text=True).split("\0")
    )
    ledger = json.loads((root / "docs/TITAN20_TRACEABILITY.json").read_text(encoding="utf-8"))
    schema_path = root / "docs/schemas/traceability.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8")) if schema_path.is_file() else None

    reg_path = ledger.get("atomic_register_path")
    reg_summary = None
    if reg_path:
        reg_file = root / reg_path
        if not reg_file.is_file():
            raise ValueError(f"Missing referenced atomic register: {reg_path}")
        reg_summary = validate_atomic_register(json.loads(reg_file.read_text(encoding="utf-8")))

    last_cache: dict[str, str | None] = {}

    def _last_commit(rel_path: str) -> str | None:
        if rel_path not in last_cache:
            proc = subprocess.run(
                ["git", "log", "-n", "1", "--format=%H", "--", rel_path],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            last_cache[rel_path] = proc.stdout.strip() or None
        return last_cache[rel_path]

    def _is_ancestor(old: str, new: str) -> bool:
        proc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", old, new],
            cwd=root,
            check=False,
        )
        return proc.returncode == 0

    stale_records = check_staleness(ledger, path_last_commit=_last_commit, is_ancestor=_is_ancestor)
    stale_set = {item["track"] for item in stale_records} if args.check_staleness else set()
    reverse = validate(ledger, tracked, schema=schema, stale_tracks=stale_set)

    if args.render_md:
        (root / "docs/TRACEABILITY_VIEW.md").write_text(render_markdown(ledger), encoding="utf-8")

    print(
        json.dumps(
            {
                "tracks": len(TRACKS),
                "atomic_register": reg_summary,
                "stale_warnings": stale_records,
                "reverse_index": reverse,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
