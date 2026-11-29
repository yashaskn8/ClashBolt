# ADR 0003: Deterministic Backend Authority and Version-Bound Immutable Oracles

- **Status:** Accepted
- **Date:** 2026-11-26
- **Related Tracks:** B5, A1, A2, A3, A4, A7, P4

## Context
An agent/LLM can hallucinate bug findings, expand its own tool privileges, or rewrite invariants to declare false passes.

## Decision
The model planner may only propose bounded typed plans (`LOCAL_MODEL_UNPROMOTED` / `DETERMINISTIC_BASELINE`). Only deterministic backend code enforces budgets, issues revocable one-use capability tokens, evaluates version-locked independent oracles (`PASS`/`FAIL`/`UNKNOWN`), and records human reviewer approvals. AI features default to **off** and can only be promoted via a linked passing nonregression evaluation on a frozen manifest.

## Consequences
- Model errors, timeouts, missing receipts, or revoked oracle versions fail closed to `UNKNOWN` or `DETERMINISTIC_FALLBACK`.
- Reviewer credentials and operator execution credentials remain strictly separated.
