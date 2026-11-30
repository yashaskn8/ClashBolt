"""Native local PostgreSQL control-plane backup with integrity verification.

Creates a new private archive only. Never restores, deletes or overwrites
an existing archive or a live database.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Callable
from datetime import datetime, timezone
from ipaddress import ip_address
from pathlib import Path
from typing import BinaryIO
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from clashbolt.target_db import validate_target_cluster

RESTORE_ARCHIVE_LIMIT = 100_000_000
MANIFEST_LIMIT = 16_384
TOMBSTONE_FORMAT = "clashbolt-revocation-tombstones-v1"
_WORKSPACE_SCHEMA_RE = re.compile(r"(?:public|cbp_[0-9a-f]{24})\Z")


def _loopback(value: str) -> bool:
    if value == "localhost":
        return True
    try:
        return ip_address(value).is_loopback
    except ValueError:
        return False


def _database_args(dsn: str) -> tuple[list[str], str]:
    try:
        config = conninfo_to_dict(dsn)
    except ValueError as error:
        raise ValueError("Invalid PostgreSQL connection string") from error
    if (
        not _loopback(config.get("host", ""))
        or (
            config.get("hostaddr")
            and not _loopback(config["hostaddr"])
        )
        or not config.get("dbname")
        or not config.get("user")
        or not config.get("password")
    ):
        raise ValueError("A password-protected loopback PostgreSQL DSN is required")
    database = config["dbname"]
    if database in ("postgres", "template0", "template1"):
        raise ValueError("Back up the dedicated ClashBolt database, not a system database")
    command = [
        "--no-password", "--host", config["host"],
        "--port", str(config.get("port", "5432")),
        "--username", config["user"], "--dbname", database,
    ]
    return command, config["password"]


def _archive_checksum(stream: BinaryIO, *, size_limit: int | None = None) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(1024 * 1024):
        size += len(chunk)
        if size_limit is not None and size > size_limit:
            raise ValueError("Restore drills are limited to 100 MB archives")
        digest.update(chunk)
    return size, digest.hexdigest()


def _open_private_artifact(path: Path) -> int:
    if os.name == "nt":
        from clashbolt._windows_backup import create_private_file

        return create_private_file(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except BaseException:
        os.close(fd)
        path.unlink(missing_ok=True)
        raise
    return fd


def backup_control(destination: Path, dsn: str) -> dict:
    """Create and fully read-verify a custom archive without password argv leaks."""
    args, password = _database_args(dsn)
    destination = destination.expanduser().resolve()
    if destination.suffix != ".dump":
        raise ValueError("Backup destination must have a .dump extension")
    if not destination.parent.is_dir():
        raise ValueError("Backup destination directory does not exist")
    manifest_path = destination.with_suffix(".sha256.json")
    if destination.exists() or manifest_path.exists():
        raise FileExistsError("Backup destination or manifest already exists")

    environment = os.environ.copy()
    for key in (
        "PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGUSER",
        "PGSERVICE", "PGPASSFILE", "PGOPTIONS", "PGPASSWORD",
    ):
        environment.pop(key, None)
    environment["PGPASSWORD"] = password
    temporary = destination.parent / f".clashbolt-backup-{uuid4().hex}.partial"
    descriptor = _open_private_artifact(temporary)
    try:
        os.close(descriptor)
        try:
            subprocess.run(
                ["pg_dump", "--format=custom", f"--file={temporary}", *args],
                env=environment, check=True, capture_output=True, timeout=180,
            )
            subprocess.run(
                ["pg_restore", "--list", str(temporary)],
                check=True, capture_output=True, timeout=30,
            )
            # Decompress and read *all* archive contents without touching a DB.
            subprocess.run(
                ["pg_restore", f"--file={os.devnull}", str(temporary)],
                check=True, capture_output=True, timeout=180,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError("Native PostgreSQL backup or integrity check failed") from error
        with temporary.open("rb") as archive:
            if archive.read(5) != b"PGDMP":
                raise ValueError("Backup does not contain a PostgreSQL custom archive")
            archive.seek(0)
            archive_size, archive_checksum = _archive_checksum(archive)
        manifest = {
            "format": "clashbolt-control-backup-v1",
            "archive_sha256": archive_checksum,
            "archive_bytes": archive_size,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "restore_status": "NOT_ATTEMPTED",
            "contains_sensitive_data": True,
        }
        # Hard links create the final archive atomically and refuse overwrite.
        os.link(temporary, destination)
        try:
            fd = _open_private_artifact(manifest_path)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    json.dump(manifest, output, sort_keys=True, indent=2)
            except BaseException:
                manifest_path.unlink(missing_ok=True)
                raise
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        return manifest
    finally:
        temporary.unlink(missing_ok=True)


def _schema_oracles_and_capabilities(
    conn: psycopg.Connection, schema: str
) -> tuple[list[str], list[str]]:
    if not _WORKSPACE_SCHEMA_RE.fullmatch(schema):
        raise ValueError("Invalid workspace schema name")
    oracles: list[str] = []
    capabilities: list[str] = []
    has_oracle = conn.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = %s AND table_name = 'oracle_proposal'
        """,
        (schema,),
    ).fetchone()
    if has_oracle:
        oracles = [
            str(r[0])
            for r in conn.execute(
                sql.SQL("SELECT id FROM {}.oracle_proposal WHERE state = 'REVOKED' ORDER BY id")
                .format(sql.Identifier(schema))
            ).fetchall()
        ]
    has_cap = conn.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = %s AND table_name = 'tool_capability'
        """,
        (schema,),
    ).fetchone()
    if has_cap:
        capabilities = [
            str(r[0])
            for r in conn.execute(
                sql.SQL("SELECT id FROM {}.tool_capability WHERE revoked = TRUE ORDER BY id")
                .format(sql.Identifier(schema))
            ).fetchall()
        ]
    return oracles, capabilities


def export_revocation_tombstones(dsn: str, destination: Path) -> dict:
    """Capture disabled accounts, revoked project grants, oracles, and tokens."""
    _database_args(dsn)
    destination = destination.expanduser().resolve()
    disabled_accounts: list[str] = []
    revoked_memberships: list[dict[str, str]] = []
    revoked_oracles: list[str] = []
    revoked_capabilities: list[str] = []
    schema_revoked_oracles: list[dict[str, str]] = []
    schema_revoked_capabilities: list[dict[str, str]] = []
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        if conn.execute("SELECT to_regclass('public.local_account')").fetchone()[0]:
            disabled_accounts = [
                r[0]
                for r in conn.execute(
                    "SELECT username FROM public.local_account"
                    " WHERE active = FALSE ORDER BY username"
                ).fetchall()
            ]
        if conn.execute("SELECT to_regclass('public.project_role_audit')").fetchone()[0]:
            rows = conn.execute(
                """
                SELECT DISTINCT a.username, r.project_id
                FROM public.project_role_audit r
                JOIN public.local_account a ON a.id = r.account_id
                WHERE r.action = 'REVOKED'
                  AND NOT EXISTS (
                      SELECT 1 FROM public.project_membership m
                      WHERE m.account_id = r.account_id AND m.project_id = r.project_id
                  )
                ORDER BY a.username, r.project_id
                """
            ).fetchall()
            revoked_memberships = [{"username": r[0], "project_id": r[1]} for r in rows]
        revoked_oracles, revoked_capabilities = _schema_oracles_and_capabilities(conn, "public")
        if conn.execute("SELECT to_regclass('public.project_workspace')").fetchone()[0]:
            schemas = [
                r[0]
                for r in conn.execute(
                    "SELECT schema_name FROM public.project_workspace"
                    " WHERE schema_name <> 'public' ORDER BY schema_name"
                ).fetchall()
            ]
            for schema in schemas:
                if not _WORKSPACE_SCHEMA_RE.fullmatch(schema):
                    continue
                s_oracles, s_caps = _schema_oracles_and_capabilities(conn, schema)
                for oid in s_oracles:
                    schema_revoked_oracles.append({"schema": schema, "id": oid})
                for cid in s_caps:
                    schema_revoked_capabilities.append({"schema": schema, "id": cid})
    doc = {
        "format": TOMBSTONE_FORMAT,
        "exported_utc": datetime.now(timezone.utc).isoformat(),
        "disabled_accounts": disabled_accounts,
        "revoked_memberships": revoked_memberships,
        "revoked_oracles": revoked_oracles,
        "revoked_capabilities": revoked_capabilities,
        "schema_revoked_oracles": schema_revoked_oracles,
        "schema_revoked_capabilities": schema_revoked_capabilities,
    }
    fd = _open_private_artifact(destination)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(doc, output, sort_keys=True, indent=2)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return doc


def _revoke_schema_oracle(restored: psycopg.Connection, schema: str, pid: UUID) -> int:
    ident = sql.Identifier(schema)
    row = restored.execute(
        sql.SQL("SELECT state FROM {}.oracle_proposal WHERE id = %s FOR UPDATE").format(ident),
        (pid,),
    ).fetchone()
    if row and row[0] == "PROPOSED":
        restored.execute(
            sql.SQL(
                """
                UPDATE {}.oracle_proposal
                SET state = 'APPROVED', reviewed_by = 'restore-tombstone',
                    reviewed_at = now()
                WHERE id = %s
                """
            ).format(ident),
            (pid,),
        )
    updated = restored.execute(
        sql.SQL(
            "UPDATE {}.oracle_proposal SET state = 'REVOKED' "
            "WHERE id = %s AND state = 'APPROVED'"
        ).format(ident),
        (pid,),
    )
    return updated.rowcount


def apply_revocation_tombstones(restored: psycopg.Connection, tombstones: dict) -> int:
    """Re-apply post-backup deletions and revocations inside the restore transaction."""
    if not isinstance(tombstones, dict) or tombstones.get("format") != TOMBSTONE_FORMAT:
        raise ValueError("Invalid revocation tombstone format")
    applied = 0
    has_accounts = bool(
        restored.execute("SELECT to_regclass('public.local_account')").fetchone()[0]
    )
    if has_accounts:
        for username in tombstones.get("disabled_accounts", []):
            if not isinstance(username, str):
                raise ValueError("Invalid disabled account tombstone entry")
            cur = restored.execute(
                """
                UPDATE public.local_account
                SET active = FALSE, session_epoch = session_epoch + 1
                WHERE username = %s AND active = TRUE
                RETURNING id
                """,
                (username,),
            ).fetchone()
            if cur:
                applied += 1
                if restored.execute("SELECT to_regclass('public.tool_capability')").fetchone()[0]:
                    restored.execute(
                        "UPDATE public.tool_capability SET revoked = TRUE "
                        "WHERE issuer_account_id = %s",
                        (cur[0],),
                    )
        for grant in tombstones.get("revoked_memberships", []):
            if (
                not isinstance(grant, dict)
                or not isinstance(grant.get("username"), str)
                or not isinstance(grant.get("project_id"), str)
            ):
                raise ValueError("Invalid revoked membership tombstone entry")
            deleted = restored.execute(
                """
                DELETE FROM public.project_membership m
                USING public.local_account a
                WHERE m.account_id = a.id
                  AND a.username = %s AND m.project_id = %s
                RETURNING m.account_id
                """,
                (grant["username"], grant["project_id"]),
            ).fetchone()
            if deleted:
                applied += 1
                if restored.execute("SELECT to_regclass('public.tool_capability')").fetchone()[0]:
                    restored.execute(
                        """
                        UPDATE public.tool_capability SET revoked = TRUE
                        WHERE issuer_account_id = %s AND issuer_project_id = %s
                        """,
                        (deleted[0], grant["project_id"]),
                    )
    if restored.execute("SELECT to_regclass('public.oracle_proposal')").fetchone()[0]:
        for proposal_id in tombstones.get("revoked_oracles", []):
            applied += _revoke_schema_oracle(restored, "public", UUID(proposal_id))
    if restored.execute("SELECT to_regclass('public.tool_capability')").fetchone()[0]:
        for cap_id in tombstones.get("revoked_capabilities", []):
            updated = restored.execute(
                "UPDATE public.tool_capability SET revoked = TRUE "
                "WHERE id = %s AND revoked = FALSE",
                (UUID(cap_id),),
            )
            applied += updated.rowcount
    for item in tombstones.get("schema_revoked_oracles", []):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("schema"), str)
            or not isinstance(item.get("id"), str)
            or not _WORKSPACE_SCHEMA_RE.fullmatch(item["schema"])
        ):
            raise ValueError("Invalid schema oracle tombstone entry")
        schema = item["schema"]
        if restored.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = 'oracle_proposal'",
            (schema,),
        ).fetchone():
            applied += _revoke_schema_oracle(restored, schema, UUID(item["id"]))
    for item in tombstones.get("schema_revoked_capabilities", []):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("schema"), str)
            or not isinstance(item.get("id"), str)
            or not _WORKSPACE_SCHEMA_RE.fullmatch(item["schema"])
        ):
            raise ValueError("Invalid schema capability tombstone entry")
        schema = item["schema"]
        if restored.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = 'tool_capability'",
            (schema,),
        ).fetchone():
            updated = restored.execute(
                sql.SQL(
                    "UPDATE {}.tool_capability SET revoked = TRUE "
                    "WHERE id = %s AND revoked = FALSE"
                ).format(sql.Identifier(schema)),
                (UUID(item["id"]),),
            )
            applied += updated.rowcount
    return applied


def verify_disposable_restore(
    archive: Path,
    control_dsn: str,
    target_admin_dsn: str,
    *,
    tombstones_path: Path | None = None,
    check_restored: Callable[[psycopg.Connection], None] | None = None,
) -> dict:
    """Restore only into a generated *new* local database, then force-remove it.

    No restore into any caller-selected existing database is supported.
    The administrator credential remains confined to this trusted CLI/test.
    """
    validate_target_cluster(target_admin_dsn, control_dsn)
    tombstones = None
    if tombstones_path is not None:
        raw_tomb = tombstones_path.expanduser().resolve().read_bytes()
        if len(raw_tomb) > 4_000_000:
            raise ValueError("Tombstone file exceeds size limit")
        tombstones = json.loads(raw_tomb.decode("utf-8"))
        if not isinstance(tombstones, dict) or tombstones.get("format") != TOMBSTONE_FORMAT:
            raise ValueError("Invalid revocation tombstone format")
    archive = archive.expanduser().resolve()
    manifest_path = archive.with_suffix(".sha256.json")
    if not archive.is_file() or not manifest_path.is_file():
        raise ValueError("Archive and SHA-256 manifest are both required")
    # pg_restore reads the same descriptor and must see the rewind at the OS level.
    with archive.open("rb", buffering=0) as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > RESTORE_ARCHIVE_LIMIT:
            raise ValueError("Restore drills are limited to 100 MB archives")
        with manifest_path.open("rb") as sidecar:
            raw_manifest = sidecar.read(MANIFEST_LIMIT + 1)
        if len(raw_manifest) > MANIFEST_LIMIT:
            raise ValueError("Backup manifest exceeds the size limit")
        try:
            manifest = json.loads(raw_manifest.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise ValueError("Invalid backup manifest") from error
        if (
            not isinstance(manifest, dict)
            or type(manifest.get("archive_bytes")) is not int
            or manifest.get("format") != "clashbolt-control-backup-v1"
            or manifest.get("archive_bytes") != size
        ):
            raise ValueError("Archive does not match the expected backup manifest")
        if _archive_checksum(stream, size_limit=RESTORE_ARCHIVE_LIMIT) != (
            size, manifest.get("archive_sha256"),
        ):
            raise ValueError("Archive does not match the expected backup manifest")
        stream.seek(0)
        return _restore_verified_archive(
            stream,
            target_admin_dsn,
            tombstones=tombstones,
            check_restored=check_restored,
        )


def _restore_verified_archive(
    archive: BinaryIO,
    target_admin_dsn: str,
    *,
    tombstones: dict | None = None,
    check_restored: Callable[[psycopg.Connection], None] | None = None,
) -> dict:
    config = conninfo_to_dict(target_admin_dsn)
    if not config.get("user") or not config.get("password"):
        raise ValueError("A dedicated native target administrator is required")
    scratch = f"cb_restore_{uuid4().hex}"
    environment = os.environ.copy()
    for key in (
        "PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGUSER",
        "PGSERVICE", "PGPASSFILE", "PGOPTIONS", "PGPASSWORD",
    ):
        environment.pop(key, None)
    environment["PGPASSWORD"] = config["password"]

    with psycopg.connect(
        target_admin_dsn, autocommit=True, connect_timeout=5
    ) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(scratch))
        )
        try:
            try:
                subprocess.run(
                    [
                        "pg_restore", "--format=custom", "--exit-on-error",
                        "--no-owner", "--no-acl",
                        "--no-password", "--host", config["host"],
                        "--port", str(config.get("port", "5432")),
                        "--username", config["user"], "--dbname", scratch,
                    ],
                    stdin=archive, env=environment, check=True, capture_output=True, timeout=180,
                )
            except (OSError, subprocess.SubprocessError) as error:
                raise RuntimeError("Disposable restore could not complete") from error
            with psycopg.connect(
                make_conninfo(target_admin_dsn, dbname=scratch),
                connect_timeout=5,
            ) as restored:
                rows = restored.execute(
                    "SELECT component, version FROM public.schema_revision"
                ).fetchall()
                revisions = {row[0]: row[1] for row in rows}
                if not {"control", "policy"}.issubset(revisions):
                    raise ValueError("Restored control/policy schema revisions missing")
                tables_present = restored.execute(
                    """
                    SELECT count(*) = 2
                    FROM pg_catalog.pg_class AS relation
                    JOIN pg_catalog.pg_namespace AS namespace
                        ON namespace.oid = relation.relnamespace
                    WHERE namespace.nspname = 'public'
                      AND relation.relname IN ('experiment_run', 'run_transition')
                      AND relation.relkind IN ('r', 'p')
                    """
                ).fetchone()[0]
                if not tables_present:
                    raise ValueError("Restored run ledger tables missing")
                tombstones_applied = (
                    apply_revocation_tombstones(restored, tombstones)
                    if tombstones is not None
                    else 0
                )
                if check_restored is not None:
                    check_restored(restored)
            return {
                "status": "RESTORE_VERIFIED",
                "restored_schema_revisions": revisions,
                "scratch_database": scratch,
                "tombstones_applied": tombstones_applied,
                "scope": "DISPOSABLE_NATIVE_CLUSTER_ONLY",
            }
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(scratch)
                )
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a private, verified native ClashBolt database archive"
    )
    parser.add_argument("destination", type=Path, help="New .dump file in an existing directory")
    args = parser.parse_args()
    dsn = os.getenv("CLASHBOLT_DATABASE_URL")
    if not dsn:
        parser.error("CLASHBOLT_DATABASE_URL must be configured")
    try:
        result = backup_control(args.destination, dsn)
    except (ValueError, FileExistsError, RuntimeError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
