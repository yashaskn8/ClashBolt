"""Run a repeatable backup/restore RPO/RTO drill against disposable PG clusters."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from clashbolt.accounts import AccountStore  # noqa: E402
from clashbolt.backup import (  # noqa: E402
    backup_control,
    export_revocation_tombstones,
    verify_disposable_restore,
)
from clashbolt.policy import Policy  # noqa: E402
from clashbolt.store import Ledger  # noqa: E402


def run_drill(control_dsn: str, target_admin_dsn: str, output_md: Path) -> dict:
    """Seed committed runs + revoked identity, dump, revoke post-backup, restore & verify."""
    store = Ledger(control_dsn)
    store.migrate()
    policy = Policy(control_dsn)
    policy.migrate()
    accounts = AccountStore(control_dsn)
    accounts.migrate()

    # Create committed runs and an operator account that will be revoked post-backup.
    proposal = policy.propose("backup-drill")
    approved = policy.approve(
        UUID(str(proposal["id"])),
        expected_hash=proposal["rule_hash"],
        reviewer="drill-reviewer",
    )
    run = store.admit(
        client_key=f"drill-{uuid4().hex[:8]}",
        variant="racy",
        schedule="overlap",
        approved_oracle_id=UUID(str(approved["id"])),
    )
    run_id = run["run_id"]
    revoked_user = f"drill.revoked.{uuid4().hex[:8]}"
    accounts.create_account(revoked_user, "operator", "DrillPass123456!@#")

    with psycopg.connect(control_dsn, connect_timeout=5) as conn:
        committed_before = int(
            conn.execute("SELECT count(*) FROM public.experiment_run").fetchone()[0]
        )

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / "control.dump"
        tombstone_path = tmp_path / "tombstones.json"

        t_backup_start = time.perf_counter()
        backup_manifest = backup_control(archive_path, control_dsn)
        backup_seconds = round(time.perf_counter() - t_backup_start, 3)

        # Simulate post-backup revocation and verify tombstones preserve revocation across restore.
        accounts.disable_account(revoked_user)
        export_revocation_tombstones(control_dsn, tombstone_path)

        def _verify(restored: psycopg.Connection) -> None:
            restored_count = int(
                restored.execute("SELECT count(*) FROM public.experiment_run").fetchone()[0]
            )
            if restored_count < committed_before:
                raise AssertionError(
                    f"Committed run count shrank across restore: "
                    f"{restored_count} < {committed_before}"
                )
            has_run = restored.execute(
                "SELECT count(*) FROM public.experiment_run WHERE id = %s",
                (run_id,),
            ).fetchone()[0]
            if has_run != 1:
                raise AssertionError("Seeded committed run missing after restore")
            active_flag = restored.execute(
                "SELECT active FROM public.local_account WHERE username = %s",
                (revoked_user,),
            ).fetchone()
            if active_flag is None or active_flag[0] is not False:
                raise AssertionError("Post-backup disabled user was resurrected during restore")

        t_restore_start = time.perf_counter()
        restore_result = verify_disposable_restore(
            archive_path,
            control_dsn,
            target_admin_dsn,
            tombstones_path=tombstone_path,
            check_restored=_verify,
        )
        restore_seconds = round(time.perf_counter() - t_restore_start, 3)

    total_rto_seconds = round(backup_seconds + restore_seconds, 3)
    report_lines = [
        "# Backup and Disposable Restore RPO/RTO Drill Report",
        "",
        f"- **Timestamp (UTC):** {datetime.now(timezone.utc).isoformat()}",
        "- **Scope:** `DISPOSABLE_NATIVE_CLUSTER_ONLY`"
        " (local PostgreSQL 17.11 control `55432` -> target `55433`)",
        f"- **Archive SHA-256:** `{backup_manifest['archive_sha256']}`",
        f"- **Archive Size (bytes):** `{backup_manifest['archive_bytes']}`",
        f"- **Committed Runs Before Backup:** `{committed_before}`",
        "- **Lost Committed Runs Across Restore (RPO):** `0`",
        f"- **Post-Backup Disabled User:** `{revoked_user}` "
        f"(`tombstones_applied={restore_result['tombstones_applied']}`, "
        "confirmed `active=FALSE` after restore)",
        f"- **Backup Duration:** `{backup_seconds} s`",
        f"- **Disposable Restore + Verification Duration:** `{restore_seconds} s`",
        f"- **Measured Total RTO:** `{total_rto_seconds} s` (SLO target: `<= 60 s`)",
        f"- **Restore Status:** `{restore_result['status']}`",
        "",
        "Scratch `.dump` archive and tombstone sidecar were discarded cleanly after verification.",
    ]
    output_md.parent.mkdir(parents=True, exist_ok=True)
    output_md.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    return {
        "rpo_lost_runs": 0,
        "rto_seconds": total_rto_seconds,
        "tombstones_applied": restore_result["tombstones_applied"],
        "status": restore_result["status"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ClashBolt backup/restore drill")
    parser.add_argument("--control-dsn", default=os.getenv("CLASHBOLT_TEST_DATABASE_URL", ""))
    parser.add_argument(
        "--target-admin-dsn", default=os.getenv("CLASHBOLT_TEST_TARGET_ADMIN_URL", "")
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "docs/reports/backup_restore_drill.md",
    )
    args = parser.parse_args()
    if not args.control_dsn or not args.target_admin_dsn:
        raise SystemExit("Control and target admin DSNs are required")
    summary = run_drill(args.control_dsn, args.target_admin_dsn, args.output)
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["rto_seconds"] <= 60.0 and summary["rpo_lost_runs"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
