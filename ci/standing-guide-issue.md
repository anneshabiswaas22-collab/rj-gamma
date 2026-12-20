# Standing Engineering & Verification Guide (RJ Gamma)

All pull requests targeting `main` MUST comply with `docs/engineering/verification.md`:

1. **4-Layer Production Completion**: Every feature ships SQLModel persistence, real HMAC-SHA256/AES-256-GCM domain logic, centralized fail-closed auth (`servers/fastapi/api/v2/rj_gamma_auth.py`), accessible Next.js UI components, and positive + negative regression tests.
2. **Master Tracker Safety**: Always use `Part of #1`, `Part of #4`, or `Part of #5`. Never write `Closes`/`Fixes` on master trackers.
3. **Required Checks**: Both `RJ Gamma Policy` and `RJ Gamma Verification Gate` must pass on the latest commit SHA before merge.
4. **PR Evidence**: Complete `.github/pull_request_template.md` with real command outputs and negative-case proof; keep incomplete PRs in Draft.
