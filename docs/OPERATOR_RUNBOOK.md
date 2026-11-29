# Native single-host operator runbook

ClashBolt is a **local synthetic concurrency lab** (`127.0.0.1`), not an externally accessible multi-tenant service. Follow [`docs/NATIVE_SETUP.md`](NATIVE_SETUP.md) and [`docs/SYSTEMD_DEPLOYMENT.md`](SYSTEMD_DEPLOYMENT.md) for host configuration.

## 1. Install & Startup Verification (Clean Host / Venv)

```bash
python -m venv /opt/clashbolt/.venv
/opt/clashbolt/.venv/bin/python -m pip install --require-hashes --no-deps -r requirements.lock
/opt/clashbolt/.venv/bin/python -m pip install --no-deps clashbolt-*.whl
/opt/clashbolt/.venv/bin/python -m clashbolt.accounts migrate
/opt/clashbolt/.venv/bin/python -m clashbolt.server --host 127.0.0.1 --port 8000
```

Verify systemd units on Linux (`postgresql.service`, `clashbolt-api.service`, `clashbolt-worker.service`, `clashbolt-target.socket`):

```bash
sudo systemctl enable --now postgresql.service clashbolt-target.socket clashbolt-worker.service clashbolt-api.service
sudo systemd-analyze security clashbolt-api.service clashbolt-worker.service clashbolt-target@.service
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:8000/api/ready
```

## 2. Backup & Erasure / Revocation Tombstone Semantics

1. Create a private control-plane backup and sidecar digest:
   ```bash
   python -m clashbolt.backup /var/backups/clashbolt/control-$(date -u +%Y%m%dT%H%M%SZ).dump
   ```
2. Export post-backup deletion and revocation tombstones (`disabled_accounts`, `revoked_memberships`, `revoked_oracles`, `revoked_capabilities`) via `clashbolt.backup.export_revocation_tombstones(dsn, path)`.
3. **What deletion/revocation reaches:** Live database grants, sessions (`session_epoch`), capabilities (`revoked = TRUE`), and oracle approvals (`REVOKED`) take effect immediately in PostgreSQL. Already-written backup `.dump` files retain historical rows until expired or overwritten according to retention schedule (`docs/DATA_CLASSIFICATION.json`).
4. **Restore rule:** Never serve reads directly from a stale backup without first re-applying all newer revocation tombstones (`verify_disposable_restore(..., tombstones_path=...)`) inside the restore transaction.

## 3. Clean-Cluster Restore Drill

Test restore only against an independent disposable cluster (`CLASHBOLT_TARGET_ADMIN_URL` on a separate loopback port):

```python
from pathlib import Path
from clashbolt.backup import verify_disposable_restore

verify_disposable_restore(
    Path("/var/backups/clashbolt/control.dump"),
    control_dsn,
    target_admin_dsn,
    tombstones_path=Path("/var/backups/clashbolt/tombstones.json"),
)
```

## 4. Schema Upgrade Procedure

1. Take and verify a `.dump` backup + export current revocation tombstones.
2. Install the hash-verified ClashBolt release wheel.
3. Run `python -m clashbolt.accounts migrate` (or `python -m clashbolt.policy`). Migrations run inside a serialized transaction lock (`SCHEMA_LOCK_ID`) and roll back atomically on SQL failure.
4. Restart `clashbolt-worker.service` and `clashbolt-api.service`, then confirm `GET /api/ready` returns `{"status": "ready"}`.

## 5. Credential Rotation

- **Named account password rotation:** `python -m clashbolt.accounts reset <username>` (hashes with `hashlib.scrypt`, increments `session_epoch`, and revokes active sessions and issued capabilities atomically).
- **Session signing key rotation (`CLASHBOLT_SESSION_SECRET`):** Update `/etc/clashbolt/api.env` with a fresh `>= 32`-character secret and restart `clashbolt-api.service`; all prior signed cookies invalidate immediately.
- **Account disable / grant revocation:** `python -m clashbolt.accounts disable <username>` or `revoke-project <username> --project <id>`.

## 6. Disabling AI Features (Runtime Kill Switch)

AI planning defaults to **off**. To guarantee zero model calls immediately:

1. **Runtime UI / API toggle:** Use **Disable AI (Kill Switch)** in the Policy Console (`POST /api/agent/ai-kill-switch` with `{"disabled": true}`), OR
2. **Environment kill switch:** Set `CLASHBOLT_AI_DISABLED=1`, unset `CLASHBOLT_LOCAL_MODEL`, and restart `clashbolt-api.service`.
All model-plan endpoints immediately fall back to `clashbolt.planner.choose_plan` (`model_status: "AI_DISABLED"`).

## 7. Incident Response & Operations Review

Inspect `GET /api/operations` (or the **Recovery Index** panel):
- **Alerts delivery channel:** `IN_APP_POLLING_ONLY` (`notifications_sent: false`); external alert routing is not configured.
- **No responsive workers with queued work:** Check `systemctl status clashbolt-worker.service`, PostgreSQL connectivity, and journal logs (`X-Request-ID` / structured UTC JSON without secrets).
- **`UNKNOWN` / `CANCELLING` / quarantined obligations:** Never infer `PASS`/`FAIL` from expired leases or worker crashes; inspect `GET /api/runs/{id}/events` and `GET /api/agent/plans/{id}/gaps`.
- **Suspected security incident:** Disable affected accounts, revoke compromised capabilities/oracles, export tombstones, follow [`SECURITY.md`](../SECURITY.md).
