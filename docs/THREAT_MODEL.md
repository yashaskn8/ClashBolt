# ClashBolt Threat Model

Scope: Native single-host synthetic concurrency lab (`SYNTHETIC_FIXTURE_ONLY`). Every boundary crossing below maps to concrete repository mitigations and TITAN-20 / OMEGA requirement IDs.

## System Data-Flow Diagram

```mermaid
flowchart TD
    OP["Operator / Reviewer Browser (Loopback 127.0.0.1)"]
    API["FastAPI Coordinator (clashbolt.api / server.py)"]
    CPG["Control PostgreSQL Cluster (5432 / 55432)"]
    WKR["Worker Process (clashbolt.worker)"]
    TRG["Disposable Fixture Runner / systemd clashbolt-target@"]
    TPG["Disposable Target PostgreSQL Cluster (5433 / 55433)"]
    MOD["Optional Loopback Model Server (127.0.0.1:11434)"]
    BKP["Private Backup Archives + Tombstones (.dump)"]

    OP -->|"TB1: Loopback HTTP + Signed HttpOnly Cookie / Header + Body Limit"| API
    API <-->|"TB2: Parameterized SQL + Schema Isolation + Locks"| CPG
    WKR <-->|"TB2: Fenced Claims (lease_generation) + Heartbeats"| CPG
    WKR -->|"TB3: Minimized Env Subprocess / AF_UNIX Target Socket"| TRG
    TRG <-->|"TB4: Ephemeral DB Role (cb_runner_*) on Separate Cluster"| TPG
    API -.->|"TB5: Optional Allowlisted JSON (AI Disabled by Default + Kill Switch)"| MOD
    CPG -->|"TB6: pg_dump Stream + SHA256 + Revocation Tombstones"| BKP
```

## Trust Boundaries & Mitigations

| Boundary | Process / Store Crossing | Enumerated Threats | Mitigations & Requirement IDs |
| --- | --- | --- | --- |
| **TB1: Browser -> FastAPI** | Untrusted HTTP client -> Coordinator | CSRF, XSS, clickjacking, host-header spoofing, oversized body DoS, brute-force login, privilege escalation (operator reviewing own rule), stale cancel/draft | Loopback/Host validation, strict `Origin` check, `Content-Security-Policy` + `nosniff` + HSTS (`SH-SEC-02`), 64 KiB body limit + paginated lists (`SH-API-03`), login rate limit + lockout + `scrypt` (`SH-SEC-09`), reviewer/operator DB-locked role separation (`CB-P4.1`, `CB-P4.2`), version-CAS (`CB-P1.2`, `CB-P5.2`), bind refusal without TLS+accounts (`SH-SEC-08`). |
| **TB2: Coordinator / Worker -> Control PG** | App processes -> PostgreSQL Ledger | SQL injection, cross-project namespace leak, duplicate terminal verdict, stale worker overwrite, clock skew, unclassified data/plaintext tokens | Parameterized SQL + server-resolved schema `cbp_*` (`CB-P4.2`), `SELECT FOR UPDATE SKIP LOCKED` + `lease_generation` fences (`CB-B2.1`), unique `(run_id, version)` (`CB-B1.2`), `timestamptz` UTC + clock-skew rejection (`SH-OPS-06`), `DATA_CLASSIFICATION` + CI schema audit (`SH-DAT-01`), hashed capability tokens (`SH-SEC-09`). |
| **TB3: Worker -> Target Runner** | Privileged Worker -> Fixture Runner | Arbitrary code/URL execution, target tampering, secret leak into child env, resource exhaustion, stale target DBs | Allowlisted fixture SHA-256 verification before dispatch (`CB-X-04`), minimized env stripping control DSN/tokens (`SH-OPS-01`), per-request `systemd` UID/mount/seccomp/CPU/memory/FD bounds (`SH-OPS-04`, `CB-B3.1`), orphan target reclamation (`CB-B3.1`). |
| **TB4: Target Runner -> Target PG** | Fixed Runner -> Target Cluster | Target contaminating control ledger, credential leakage, SQL tampering | `validate_target_cluster` enforces distinct port & loopback cluster (`CB-B3.1`), ephemeral role with `CONNECTION LIMIT 2` and narrow `SELECT, UPDATE` table grants (`target_db.py`). |
| **TB5: Coordinator -> Optional Local Model** | Coordinator -> `127.0.0.1:11434` | Prompt injection in fixture evidence, outbound data exfiltration, unrecognized/unpinned model weights, runaway budget, unvalidated plan turning into authority, stale eval reuse | Instruction/data JSON role separation + injection canary harness (`AI-HAR-05`, `AI-CTX-02`), outbound redaction/allowlist (`AI-GRD-02`), digest pinning (`AI-GRD-03`), atomic daily token reservations (`CB-B7.4`), deterministic fallback + runtime kill switch (`AI-HAR-04`, `AI-ARC-02`), AI off by default + nonregression gate (`AI-EVAL-10`). |
| **TB6: Control PG -> Backup / Evidence Artifacts** | PG / Bundle Export -> Disk | Restored revoked account/oracle becoming active again, tampered ZIP/wheel/SBOM, leaked secrets in repo or logs | Revocation tombstones re-applied before reads on restore (`SH-DAT-02`), SHA-256 manifests + clean-host restore drill (`SH-DAT-03`), `ci/check_secrets.py` (`SH-SEC-03`), structured JSON logs redacting canary secrets/evidence (`SH-OPS-01`), CycloneDX SBOM & SLSA provenance (`SH-REL-04`, `SH-REL-05`). |
