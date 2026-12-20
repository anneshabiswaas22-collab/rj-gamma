# RJ Gamma Engineering Verification Standard

Every pull request and feature batch targeting `main` MUST satisfy this verification baseline before merge.

## 1. Mandatory 4-Layer Vertical Completion Standard

No feature may be marked complete or merged as a skeleton or partial stub. Every feature MUST ship all four layers together:

1. **Layer 1 — Real Persistence & Schema**: Normalized SQLModel tables under `servers/fastapi/models/sql/` with primary keys, composite `(tenant_id, ...)` indexes, and typed async repository adapters wired via `servers/fastapi/api/lifespan.py` (never volatile in-memory maps as sole storage).
2. **Layer 2 — Production Domain Logic & Cryptography**: Real HMAC-SHA256 / SHA-256 / AES-256-GCM cryptography with `hmac.compare_digest` constant-time checks; strict per-tenant isolation (no global degraded-mode singletons); optimistic locking (`expected_version` returning `409 Conflict`); server-measured telemetry; cascading deletes that prevent resurrection; DAG cycle detection; and immutable usage accounting.
3. **Layer 3 — Fail-Closed Authenticated API & RBAC**: Every FastAPI v2 endpoint wired through `servers/fastapi/api/v2/rj_gamma_auth.py` enforcing:
   - `401 UNAUTHENTICATED` on missing/invalid credentials or spoofed-only headers (`x-tenant-id`, `x-actor-id`, `x-actor-roles`, `x-actor-permissions`)
   - `403 TENANT_MISMATCH` / `403 TENANT_HEADER_MISMATCH` / `403 FORBIDDEN_ROLE` (empty roles always denied)
   - `400` on malformed input or cyclic graphs, `409` on optimistic lock conflict
   - `Cache-Control: no-store` on all auth/error responses
4. **Layer 4 — Accessible UI & Positive/Negative Regression Tests**: Real React/Next.js UI components under `servers/nextjs/components/` with explicit loading, empty, error, and active/degraded states, paired with both positive and negative automated regression tests.

## 2. Canonical Local & CI Verification Commands

```bash
# 1. Python lint & format check (0 errors, 0 warnings)
ruff check servers/fastapi/api/v2 servers/fastapi/core servers/fastapi/models/sql servers/fastapi/tests

# 2. FastAPI unit, auth, and feature regression tests with JSON report
cd servers/fastapi && pytest tests/unit/test_rj_gamma_auth.py tests/brand_locked -v

# 3. PR evidence & diff policy validator unit tests
node --test scripts/ci/verify-pr-evidence.test.mjs

# 4. Fail-closed PR evidence & test-report gate
node scripts/ci/verify-pr-evidence.mjs --test-report <report.json>
```

## 3. Master Tracker & Branch Safety Rules

- NEVER write `Closes #1`, `Fixes #1`, `Closes #4`, `Fixes #4`, `Closes #5`, or `Fixes #5` in commit messages, PR titles, or PR bodies. Always reference `Part of #<tracker> (<FEATURE_IDs>)`.
- Keep incomplete PRs in **Draft** until every item in `.github/pull_request_template.md` is verified with real command output.
- Zero `it.skip`, `test.skip`, `describe.skip`, `it.only`, `test.only`, `pytest.mark.skip`, `continue-on-error: true` in required workflows, or unresolved `TODO`/`FIXME` in added source lines.
- Never commit hardcoded `/tmp/` or `/workspace/` paths (`git grep -I -n -E '(^|[[:space:]"=])/(tmp|workspace)/'` must return 0 matches).
