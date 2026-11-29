# Security Policy

## Reporting a Vulnerability

Please report suspected security vulnerabilities **privately** rather than opening a public GitHub issue or posting details in pull requests.

- **Private reporting channel:** GitHub Private Vulnerability Reporting / Security Advisories on `https://github.com/yashaskn8/ClashBolt/security/advisories/new`.
- **Fallback private contact:** Repository maintainers (`@yashaskn8`) via private maintainer contact listed in GitHub profile/advisories.
- **Acknowledgement target:** Within **7 calendar days** of receipt.
- **Triage & remediation target:** Critical and high-severity issues in supported releases are prioritized for coordinated remediation; disclosure timing is coordinated with the reporter (default 90-day disclosure window unless both parties agree earlier after a fix ships).

Please include:
1. Affected commit SHA or release version.
2. Exact component (`backend/clashbolt/*`, `frontend/src/*`, `deploy/systemd/*`, `ci/*`).
3. Minimal reproduction steps and security impact (e.g., authorization bypass, cross-project leak, secret exposure, CI gate bypass).

## Supported Versions

| Version | Supported | Notes |
| --- | --- | --- |
| `0.2.x` (`main`) | Yes | Active development line; security fixes applied directly to `main`. |
| `< 0.2.0` | No | Unsupported historical prototypes. |

## Scope Boundaries

ClashBolt is a **local, loopback-only, synthetic concurrency lab** (`127.0.0.1`).

- Arbitrary external URLs, untrusted target programs, arbitrary SQL execution, public self-registration, and automatic AI policy promotion are deliberately unsupported and refused by backend validation.
- Dependency vulnerability policy: CI runs `pip_audit --strict`, `npm audit --audit-level=high`, `npm audit --omit=dev --audit-level=high`, `bandit -r backend/clashbolt -ll -ii -q`, and secret scanning. Zero unexcepted high or critical vulnerabilities are permitted; any future temporary exception requires a documented owner, justification, mitigation, and explicit expiry date (currently zero active exceptions).
