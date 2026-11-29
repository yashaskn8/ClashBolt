# Single-Host Service-Level Objectives (SLOs)

Scope: Single loopback host (`127.0.0.1`) serving synthetic fixture workflows against local PostgreSQL 17/18. External multi-node availability, WAN latency, and 24-hour soak endurance remain out of scope (`SH-TST-03`).

## Declared Targets

| Indicator | Objective | Measurement Window & Method |
| --- | --- | --- |
| Read endpoint availability (`/api/health`, `/api/ready`, `/api/catalog`, `/api/runs`, `/api/operations`) | `>= 99.9%` non-5xx responses when local PG is healthy | Measured via repeatable local loopback load benchmark (`ci/measure_slos.py` -> `docs/reports/slo_measurement.json`) |
| Catalog / health endpoint latency (`GET /api/health`, `GET /api/catalog`) | `p95 <= 50 ms` on warmed single host (loopback) | Measured over >= 100 local requests per endpoint |
| Unpooled SCRAM PG read endpoint latency (`GET /api/ready`, `GET /api/runs`, `GET /api/operations`) | `p95 <= 250 ms` on warmed single host (includes per-call SCRAM-SHA-256 PG connect) | Measured over >= 100 local requests per endpoint |
| Versioned cancel command ack (`POST /api/runs/{id}/cancel`) | `p95 <= 250 ms` | Measured from local FastAPI + PG 17.11 cluster |
| Control-plane backup & disposable restore RTO | `<= 60 seconds` (control DB archive + scratch restore + schema check) | Measured by `docs/reports/backup_restore_drill.md` |
| Control-plane committed-run RPO | `0` lost committed runs under synchronous primary / archive checkpoint | Measured by `ci/check-control-crash-recovery.py`, `ci/check-control-failover.py`, and backup drill |
