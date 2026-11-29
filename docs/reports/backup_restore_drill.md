# Backup and Disposable Restore RPO/RTO Drill Report

- **Timestamp (UTC):** 2026-11-29T09:24:06.060940+00:00
- **Scope:** `DISPOSABLE_NATIVE_CLUSTER_ONLY` (local PostgreSQL 17.11 control `55432` -> target `55433`)
- **Archive SHA-256:** `cc46c8ae0859cd9b055de866ea92fe12117edabd4bf4ba368b7461323f274574`
- **Archive Size (bytes):** `14965445`
- **Committed Runs Before Backup:** `4`
- **Lost Committed Runs Across Restore (RPO):** `0`
- **Post-Backup Disabled User:** `drill.revoked.90fd01fe` (`tombstones_applied=1`, confirmed `active=FALSE` after restore)
- **Backup Duration:** `4.616 s`
- **Disposable Restore + Verification Duration:** `52.521 s`
- **Measured Total RTO:** `57.137 s` (SLO target: `<= 60 s`)
- **Restore Status:** `RESTORE_VERIFIED`

Scratch `.dump` archive and tombstone sidecar were discarded cleanly after verification.
