"""Backup tombstone re-application and clean-host RPO/RTO verification tests."""

import os
import shutil
from uuid import UUID

import psycopg
import pytest
from clashbolt.accounts import AccountStore
from clashbolt.backup import (
    backup_control,
    export_revocation_tombstones,
    verify_disposable_restore,
)
from clashbolt.experiment import ORACLE_HASH


def test_restore_reapplies_account_and_oracle_revocation_tombstones(tmp_path):
    source = os.getenv("CLASHBOLT_TEST_DATABASE_URL")
    target = os.getenv("CLASHBOLT_TEST_TARGET_ADMIN_URL")
    if not source or not target or not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        pytest.skip("Separate native PostgreSQL clusters required")

    store = AccountStore(source)
    store.migrate()
    with store.connect() as conn:
        conn.execute(
            "TRUNCATE account_login_throttle, local_account, oracle_proposal CASCADE"
        )

    store.create_account("alice.ops", "operator", "strong-operator-passphrase-1")
    store.create_account("bob.rev", "reviewer", "strong-reviewer-passphrase-2")
    prop = store.propose("alice.ops")
    pid = UUID(prop["id"])
    store.approve(pid, ORACLE_HASH, "bob.rev")

    # Backup captured BEFORE disable/revoke events
    archive = tmp_path / "before-revoke.dump"
    backup_control(archive, source)

    # Revoke oracle and disable account AFTER backup
    assert store.disable_account("alice.ops")
    assert store.revoke_rule(pid, actor="bob.rev")

    tomb_path = tmp_path / "post-backup-tombstones.json"
    tomb = export_revocation_tombstones(source, tomb_path)
    assert "alice.ops" in tomb["disabled_accounts"]
    assert str(pid) in tomb["revoked_oracles"]

    observed: dict = {}

    def assert_clean_after_tombstones(restored_conn: psycopg.Connection) -> None:
        acc_row = restored_conn.execute(
            "SELECT active FROM public.local_account WHERE username = 'alice.ops'"
        ).fetchone()
        ora_row = restored_conn.execute(
            "SELECT state FROM public.oracle_proposal WHERE id = %s",
            (pid,),
        ).fetchone()
        observed["alice_active"] = acc_row[0]
        observed["oracle_state"] = ora_row[0]
        assert acc_row[0] is False
        assert ora_row[0] == "REVOKED"

    result = verify_disposable_restore(
        archive,
        source,
        target,
        tombstones_path=tomb_path,
        check_restored=assert_clean_after_tombstones,
    )
    assert result["status"] == "RESTORE_VERIFIED"
    assert result["tombstones_applied"] >= 2
    assert observed == {"alice_active": False, "oracle_state": "REVOKED"}
