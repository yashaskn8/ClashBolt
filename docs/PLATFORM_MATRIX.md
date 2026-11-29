# Supported Platform Matrix

Every declared runtime version below is executed by mandatory CI jobs in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). ClashBolt does **not** declare support for wider OS, Python, PostgreSQL, or Node ranges than those continuously tested.

| Dimension | Declared Support | CI / Local Verification |
| --- | --- | --- |
| Operating System (Release & Host Isolation) | Ubuntu Linux (native `ubuntu-latest` / systemd) | Continuous GitHub Actions (`backend`, `browser`, `redteam`, `security`, `compatibility`, `package`, `workflowlint`) + `ci/check-target-service.sh` |
| Operating System (Local Development Lab) | Windows 11 (native Python + PG 17 + Node 22) | Local developer test runs against disposable PG 17.11 clusters; POSIX SIGKILL/systemd paths gated cleanly on Linux CI |
| Python | `3.11`, `3.12`, `3.13`, `3.14` (`>=3.11,<3.15`) | `compatibility` matrix (`3.11`, `3.13`) + primary `backend`/`package`/`security`/`redteam` (`3.12`) + native host fixture venv (`3.14`) |
| PostgreSQL | Native PostgreSQL `17` / `18` (separate control & target clusters) | `ubuntu-latest` native PostgreSQL 17/18 + local PG `17.11` |
| Node.js | `22` LTS | `frontend`, `browser`, `security`, `package` jobs (`node-version: '22'`) |
| Browsers | Chromium (Playwright-managed build) | `browser` job (`memory`, `static`, `accounts` modes) |
| Containers / External Orchestrators | **None supported** (native only) | Explicitly prohibited by project policy & ADR-0001 |
