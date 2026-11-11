# Security

InsightPilot is a student project that runs on synthetic data. It has no production users and no real customer data.

## Reporting a problem

Please report a vulnerability privately to the repository owner through GitHub. Do not open a public issue. Include the steps to reproduce it and what you expected to happen.

## Supported versions

Only the latest commit on `master` is maintained.

## How the project handles security

- Threats, controls, the tests that prove them, and the remaining risks: [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md).
- Secrets come from environment variables or `.env`, which git ignores. CI scans the full history with gitleaks.
- Dependencies are checked with `pip-audit` in CI.
- The container runs as a non-root user, and only `var/` is writable.

## If a key is exposed

1. Revoke it at the provider and create a new one.
2. Update `.env` and the hosting dashboard, then redeploy.
3. If it reached git, removing it in a later commit is not enough: the old commit still holds it. Treat it as public.
