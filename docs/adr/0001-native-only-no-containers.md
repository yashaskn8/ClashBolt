# ADR 0001: Native Python, PostgreSQL, and Node Only (No Containers)

- **Status:** Accepted
- **Date:** 2026-11-26
- **Related Tracks:** B1, B2, B3, P1–P5

## Context
ClashBolt investigates application-level concurrency invariants on synthetic targets. Introducing Docker, Docker Compose, Kubernetes, Temporal, Redis, or Kafka adds operational complexity and obscures the durable control-plane transaction boundary.

## Decision
Run ClashBolt exclusively on native Python (`>=3.11,<3.14`), native PostgreSQL (`17`/`18`), native Node (`22`), and native Linux `systemd` units for service/socket isolation (`deploy/systemd/*`).

## Consequences
- Every state transition, lock, queue claim, and lease fence lives directly in PostgreSQL and Python without external broker ambiguity.
- Local development runs cleanly on native Windows and Linux without container daemons; Linux `systemd` host boundaries are verified continuously on Linux CI.
