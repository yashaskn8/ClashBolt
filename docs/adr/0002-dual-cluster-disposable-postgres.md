# ADR 0002: Separate Native Control and Disposable Target PostgreSQL Clusters

- **Status:** Accepted
- **Date:** 2026-11-26
- **Related Tracks:** B1, B3, B7

## Context
Running synthetic experiment SQL mutations inside the same PostgreSQL cluster/database as the durable run ledger risks table interference, connection exhaustion, or credential leakage.

## Decision
Enforce separate local loopback PostgreSQL clusters (`validate_target_cluster` rejects identical ports or non-loopback hosts). The worker holds target-admin credentials solely to provision ephemeral per-run databases (`cb_target_<uuid>`) and column-restricted roles (`cb_runner_<uuid>`), and tears them down by generation after execution or orphan cleanup.

## Consequences
- Target runs cannot mutate or read the control ledger (`experiment_run`, `oracle_proposal`, `local_account`).
- Target databases are explicitly disposable (`UNKNOWN` vs `CLEANED` states tracked) while recognizing a PostgreSQL cluster separation is not an OS kernel sandbox (`systemd` units provide OS UID/namespace containment on Linux).
