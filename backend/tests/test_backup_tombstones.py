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


def test_restore_reapplies_isolated_project_schema_tombstones(tmp_path):
    """Per-project schema oracle and capability revocations survive restore."""
    from clashbolt.backup import TOMBSTONE_FORMAT, apply_revocation_tombstones
    from clashbolt.policy import Policy

    source = os.getenv("CLASHBOLT_TEST_DATABASE_URL")
    target = os.getenv("CLASHBOLT_TEST_TARGET_ADMIN_URL")
    if not source or not target or not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        pytest.skip("Separate native PostgreSQL clusters required")

    store = AccountStore(source)
    store.migrate()
    with store.connect() as conn:
        existing = conn.execute(
            "SELECT schema_name FROM project_workspace WHERE project_id = 'proj_tomb'"
        ).fetchone()
        if existing:
            old_schema = existing["schema_name"]
            conn.execute(f"DROP SCHEMA IF EXISTS {old_schema} CASCADE")
            conn.execute("DELETE FROM project_membership WHERE project_id = 'proj_tomb'")
            conn.execute("DELETE FROM project_workspace WHERE project_id = 'proj_tomb'")
            conn.execute("DELETE FROM project_quota WHERE project_id = 'proj_tomb'")
        conn.execute(
            "TRUNCATE account_login_throttle, local_account, oracle_proposal CASCADE"
        )

    schema = store.create_project("proj_tomb")
    op_acc = store.create_account("proj.op", "operator", "strong-operator-passphrase-1")
    store.create_account("proj.rev", "reviewer", "strong-reviewer-passphrase-2")
    store.grant_project_role("proj.op", "operator", "proj_tomb")
    store.grant_project_role("proj.rev", "reviewer", "proj_tomb")
    proj_policy = Policy(source, schema=schema, project_id="proj_tomb")
    prop = proj_policy.propose("proj.op")
    pid = UUID(prop["id"])
    proj_policy.approve(pid, ORACLE_HASH, "proj.rev")
    cap = proj_policy.issue(
        pid, "racy", "overlap", max_calls=1, lifetime_seconds=300,
        issuer_account_id=UUID(op_acc),
    )
    cid = UUID(cap["capability_id"])

    archive = tmp_path / "project-before-revoke.dump"
    backup_control(archive, source)

    assert proj_policy.revoke_rule(pid, actor="proj.rev")
    assert proj_policy.revoke_capability(cid)

    tomb_path = tmp_path / "project-tombstones.json"
    tomb = export_revocation_tombstones(source, tomb_path)
    assert {"schema": schema, "id": str(pid)} in tomb["schema_revoked_oracles"]
    assert {"schema": schema, "id": str(cid)} in tomb["schema_revoked_capabilities"]

    def assert_project_schema_clean(restored_conn: psycopg.Connection) -> None:
        o_state = restored_conn.execute(
            f"SELECT state FROM {schema}.oracle_proposal WHERE id = %s", (pid,)
        ).fetchone()[0]
        c_revoked = restored_conn.execute(
            f"SELECT revoked FROM {schema}.tool_capability WHERE id = %s", (cid,)
        ).fetchone()[0]
        assert o_state == "REVOKED"
        assert c_revoked is True

    res = verify_disposable_restore(
        archive, source, target, tombstones_path=tomb_path,
        check_restored=assert_project_schema_clean,
    )
    assert res["status"] == "RESTORE_VERIFIED"
    assert res["tombstones_applied"] >= 2

    with psycopg.connect(source) as raw_conn:
        with pytest.raises(ValueError):
            apply_revocation_tombstones(
                raw_conn,
                {
                    "format": TOMBSTONE_FORMAT,
                    "schema_revoked_oracles": [{"schema": "pg_catalog", "id": str(pid)}],
                },
            )
    with store.connect() as conn:
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        conn.execute("DELETE FROM project_membership WHERE project_id = 'proj_tomb'")
        conn.execute("DELETE FROM project_workspace WHERE project_id = 'proj_tomb'")
        conn.execute("DELETE FROM project_quota WHERE project_id = 'proj_tomb'")
