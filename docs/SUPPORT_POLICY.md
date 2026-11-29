# Support, Deprecation, and End-of-Life Policy

## Support Window
- **Active release line (`0.2.x`):** Receives bug fixes, dependency security updates, and regression coverage directly on `main` for a minimum of **6 months** following superseding minor release announcement, or until replaced by a documented `0.3.0` milestone.
- **No prior minor release (`< 0.2.0`)** is supported.

## Security Fix Policy
- High and critical dependency or application security defects affecting `0.2.x` are patched directly on `main` with accompanying negative regression tests before merge/push.
- See [`SECURITY.md`](../SECURITY.md) for private disclosure channels and the 7-day acknowledgement target.

## Deprecation & End-of-Life (EOL) Policy
- **Advance notice:** Non-security breaking API/CLI/schema removals receive at least **30 calendar days** notice (and one minor release cycle where applicable) in `CHANGELOG.md` and `docs/OPERATOR_RUNBOOK.md`.
- **Emergency security deprecations:** Unsafe modes or vulnerable defaults may be disabled or tightened immediately with changelog disclosure.
- **Data retention at EOL:** Operators can export certified witness bundles (`.zip`) and PostgreSQL backups (`clashbolt.backup`) before retiring an instance.
