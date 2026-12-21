# Contributing to RJ Gamma

Thank you for contributing to RJ Gamma! All contributors (human and automated) must follow these engineering standards.

## Development Workflow

1. Branch from `main` using descriptive names (`feat/...`, `fix/...`, `prod/batch-...`, or `chore/...`).
2. Follow the **4-Layer Vertical Completion Standard** in `docs/engineering/verification.md`:
   - Layer 1: Real SQLModel persistence & composite tenant-scoped indexes (`servers/fastapi/models/sql/`).
   - Layer 2: Production domain logic with real cryptography (HMAC-SHA256 / SHA-256 / AES-256-GCM), strict per-tenant isolation, optimistic locking (`409 Conflict`), and cascading deletes.
   - Layer 3: Fail-closed authenticated FastAPI v2 endpoints wired through `servers/fastapi/api/v2/rj_gamma_auth.py`.
   - Layer 4: Accessible Next.js UI components (`servers/nextjs/components/`) and comprehensive positive + negative automated regression tests.
3. Keep pull requests strictly scoped. Do not modify unrelated config files or shared wiring files (`servers/fastapi/api/main.py`, `servers/fastapi/api/middlewares.py`, `servers/fastapi/services/database.py`) when adding v2 features.
4. Never use `Closes #1`, `Closes #4`, or `Closes #5` on master tracker issues. Always reference `Part of #<tracker> (<FEATURE_IDs>)`.

## Mandatory Local Verification Before Opening a PR

```bash
ruff check servers/fastapi/api/v2 servers/fastapi/core servers/fastapi/models/sql servers/fastapi/tests
node --test scripts/ci/verify-pr-evidence.test.mjs
node scripts/ci/verify-pr-evidence.mjs --test-report <report.json>
```

Keep incomplete PRs in **Draft** until all acceptance evidence and automated checks in `.github/pull_request_template.md` pass cleanly. See `docs/engineering/controls.md` and `docs/engineering/incidents.md` for details.
