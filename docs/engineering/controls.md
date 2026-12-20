# RJ Gamma Automated Controls & Governance Inventory

## In-Repository Automated Controls

| Control | Path | Enforcement Mechanism |
| --- | --- | --- |
| PR Evidence & Diff Policy Validator | `scripts/ci/verify-pr-evidence.mjs` | Fail-closed CLI validating PR template sections, master-tracker safety (`Part of #`), negative-case proof, skipped/focused tests, spoofable identity headers, placeholder crypto (FNV-1a/MD5), and JSON test reports. |
| Policy Validator Unit Tests | `scripts/ci/verify-pr-evidence.test.mjs` | Positive & negative Node `--test` suite proving every policy rule passes valid inputs and rejects violations. |
| Hardened Two-Job Verification Gate | `.github/workflows/rj-gamma-verification-gate.yml` | Pinned-SHA GitHub Actions workflow with `step-security/harden-runner`, Job 1 (`RJ Gamma Policy`) and Job 2 (`RJ Gamma Verification Gate`, `needs: [policy]`, `if: always()`). |
| Centralized Fail-Closed Auth & RBAC Guard | `servers/fastapi/api/v2/rj_gamma_auth.py` | Cryptographically verified Bearer/API-key/session extraction, strict `401`/`403` error envelopes with `Cache-Control: no-store`, empty-role denial, and tenant header mismatch blocking. |
| Auth Guard Regression Suite | `servers/fastapi/tests/unit/test_rj_gamma_auth.py` | Full positive and negative pytest coverage for 401/403/header-spoof/RBAC/tamper scenarios. |
| Mandatory PR Template | `.github/pull_request_template.md` | Enforces Acceptance Evidence table, before-fix/negative proof, exact commands/outputs, and 8-item checklist. |
| Protected Path Ownership | `CODEOWNERS` | Requires review on `.github/workflows/`, `scripts/ci/`, `ci/`, `docs/engineering/`, `servers/fastapi/api/v2/rj_gamma_auth.py`, `AGENTS.md`, and `CONTRIBUTING.md`. |

## Host-Side Activation Commands (Repo Admin)

Install main branch protection ruleset requiring `RJ Gamma Policy` and `RJ Gamma Verification Gate`:

```bash
bash ci/protect-main.sh
```

Create or update and pin the standing governance issue:

```bash
bash ci/install-standing-guide.sh
```
