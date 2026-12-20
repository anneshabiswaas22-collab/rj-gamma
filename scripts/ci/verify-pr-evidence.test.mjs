import assert from "node:assert/strict";
import test from "node:test";
import {
  validateDiff,
  validatePrBody,
  validateTestReport,
} from "./verify-pr-evidence.mjs";

const VALID_PR_BODY = `## Summary
Part of #4 (R30-F01..R30-F05)

## Acceptance Evidence
| Layer | Check | Result |
| --- | --- | --- |
| All 4 Layers | pytest + node --test | 100% PASS |

## Before-Fix / Negative-Case Proof
Verified 401 on spoofed headers, 403 on cross-tenant access and viewer writes, 409 on stale optimistic version, and 422 on SSRF/cycle attacks.

## Commands Executed & Observed Outputs
\`\`\`bash
ruff check . && pytest -v
\`\`\`

## Verification Checklist
- [x] Layer 1 complete
- [x] Layer 2 complete
- [x] Layer 3 complete
- [x] Layer 4 complete
- [x] Master tracker safety verified
- [x] Zero hardcoded temp paths
- [x] Zero PR #3 conflicts
- [x] Ready for review
`;

test("valid PR body passes all checks", () => {
  assert.deepEqual(validatePrBody(VALID_PR_BODY), []);
});

test("PR body fails closed on missing sections and unchecked boxes", () => {
  const bad = VALID_PR_BODY.replace("- [x] Layer 1 complete", "- [ ] Layer 1 complete").replace(
    "## Acceptance Evidence",
    "## Notes"
  );
  const errs = validatePrBody(bad);
  assert.ok(errs.some((e) => e.includes("Acceptance Evidence")));
  assert.ok(errs.some((e) => e.includes("unchecked")));
});

test("PR body fails closed on Closes/Fixes targeting master trackers #1, #4, #5", () => {
  const bad = `${VALID_PR_BODY}\nCloses #4\nFixes #5\n`;
  const errs = validatePrBody(bad);
  assert.ok(errs.some((e) => e.includes("master tracker #4")));
  assert.ok(errs.some((e) => e.includes("master tracker #5")));
});

test("PR body fails closed when negative-case proof is missing or empty", () => {
  const bad = VALID_PR_BODY.replace(
    "Verified 401 on spoofed headers, 403 on cross-tenant access and viewer writes, 409 on stale optimistic version, and 422 on SSRF/cycle attacks.",
    "<!-- empty -->"
  );
  const errs = validatePrBody(bad);
  assert.ok(errs.some((e) => e.includes("Before-Fix / Negative-Case Proof")));
});

test("diff validator passes clean production code and catches all forbidden patterns", () => {
  const cleanDiff = [
    "+++ b/servers/fastapi/core/example.py",
    "+import hashlib",
    "+digest = hashlib.sha256(b'ok').hexdigest()",
  ].join("\n");
  assert.deepEqual(validateDiff(cleanDiff), []);

  const badDiff = [
    "+++ b/servers/nextjs/tests/sample.test.mjs",
    "+it.skip('hidden failure', () => {});",
    "+++ b/.github/workflows/ci.yml",
    "+    continue-on-error: true",
    "+on: pull_request_target",
    "+++ b/servers/fastapi/api/v2/sample_router.py",
    "+roles = request.headers.get('x-actor-roles')",
    "+# TODO: finish auth later",
    "+h = 2166136261",
    "+m = hashlib.md5(b'bad').hexdigest()",
  ].join("\n");

  const errs = validateDiff(badDiff);
  assert.ok(errs.some((e) => e.includes("skipped/focused")));
  assert.ok(errs.some((e) => e.includes("continue-on-error")));
  assert.ok(errs.some((e) => e.includes("pull_request_target")));
  assert.ok(errs.some((e) => e.includes("Spoofable raw identity/role header")));
  assert.ok(errs.some((e) => e.includes("TODO/FIXME")));
  assert.ok(errs.some((e) => e.includes("FNV-1a/MD5")));
});

test("test report validator passes 100% green reports and fails empty, failing, or skipped reports", () => {
  assert.deepEqual(
    validateTestReport({ summary: { total: 42, passed: 42, failed: 0, skipped: 0 } }),
    []
  );
  assert.ok(
    validateTestReport({ summary: { total: 0, passed: 0, failed: 0, skipped: 0 } }).length > 0
  );
  assert.ok(
    validateTestReport({ summary: { total: 10, passed: 9, failed: 1, skipped: 0 } }).length > 0
  );
  assert.ok(
    validateTestReport({ summary: { total: 10, passed: 9, failed: 0, skipped: 1 } }).length > 0
  );
});
