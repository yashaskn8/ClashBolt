# ADR 0004: Schema-Isolated Named Accounts and Synthetic-Fixture-Only Boundaries

- **Status:** Accepted
- **Date:** 2026-11-26
- **Related Tracks:** P1, P4, B7, S1

## Context
Unrestricted external target URLs, user scripts, or public signup create unsafe execution and confused-deputy risks outside ClashBolt's verified scope.

## Decision
Restrict experiments strictly to allowlisted, digest-verified shipped local synthetic fixtures (`ALLOWED_FIXTURES`), lock per-project data into dedicated PostgreSQL schemas (`cbp_<hash>`) selected server-side from `project_workspace`, verify live `project_membership` under row locks per transaction, and require trusted local CLI provisioning for accounts and projects.

## Consequences
- Every API response and browser view displays `SYNTHETIC_FIXTURE_ONLY` scope boundaries.
- Revoking a user grant or disabling an account atomically increments `session_epoch` and revokes issued capabilities across all project schemas.
