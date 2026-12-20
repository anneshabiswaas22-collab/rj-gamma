#!/usr/bin/env node
/**
 * Fail-closed PR Evidence, Diff, and Test-Report Policy Validator for RJ Gamma.
 *
 * Usage:
 *   node scripts/ci/verify-pr-evidence.mjs [--pr-body <file>] [--diff <file>] [--test-report <file>]
 */

import fs from "node:fs";
import path from "node:path";

const MASTER_TRACKER_NUMBERS = new Set(["1", "4", "5"]);

const REQUIRED_PR_SECTIONS = [
  "## Summary",
  "## Acceptance Evidence",
  "## Before-Fix / Negative-Case Proof",
  "## Commands Executed & Observed Outputs",
  "## Verification Checklist",
];

function parseArgs(argv) {
  const opts = { prBody: null, diff: null, testReports: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--pr-body" && argv[i + 1]) {
      opts.prBody = argv[++i];
    } else if (arg === "--diff" && argv[i + 1]) {
      opts.diff = argv[++i];
    } else if (arg === "--test-report" && argv[i + 1]) {
      opts.testReports.push(argv[++i]);
    } else if (arg === "--help" || arg === "-h") {
      console.log(
        "Usage: node scripts/ci/verify-pr-evidence.mjs [--pr-body <file>] [--diff <file>] [--test-report <file>]"
      );
      process.exit(0);
    } else {
      throw new Error(`Unknown or incomplete CLI argument: ${arg}`);
    }
  }
  return opts;
}

export function validatePrBody(bodyText) {
  const errors = [];
  if (!bodyText || bodyText.trim().length === 0) {
    errors.push("PR body is empty.");
    return errors;
  }

  // (a) Required sections
  for (const heading of REQUIRED_PR_SECTIONS) {
    if (!bodyText.includes(heading)) {
      errors.push(`Missing required PR template section: "${heading}"`);
    }
  }

  // (a) Unchecked checklist items
  const uncheckedMatches = bodyText.match(/^\s*-\s*\[\s\]\s+.+$/gm) || [];
  if (uncheckedMatches.length > 0) {
    errors.push(
      `Found ${uncheckedMatches.length} unchecked Verification Checklist item(s); all checklist items must be checked.`
    );
  }
  const checkedMatches = bodyText.match(/^\s*-\s*\[[xX]\]\s+.+$/gm) || [];
  if (checkedMatches.length < 8) {
    errors.push(
      `Expected at least 8 checked checklist items, found ${checkedMatches.length}.`
    );
  }

  // (b) Auto-close keywords targeting master trackers
  const closeRegex = /\b(?:close|closes|closed|fix|fixes|fixed|resolve|resolves|resolved)\s+#(\d+)\b/gi;
  let match;
  while ((match = closeRegex.exec(bodyText)) !== null) {
    const issueNum = match[1];
    if (MASTER_TRACKER_NUMBERS.has(issueNum)) {
      errors.push(
        `Forbidden auto-close keyword "${match[0]}" targeting master tracker #${issueNum}. Use "Part of #${issueNum}" instead.`
      );
    }
  }

  // (c) Negative-case / before-fix proof non-empty
  const negIdx = bodyText.indexOf("## Before-Fix / Negative-Case Proof");
  if (negIdx !== -1) {
    const afterNeg = bodyText.slice(negIdx + "## Before-Fix / Negative-Case Proof".length);
    const nextHeadingIdx = afterNeg.search(/\n##\s+/);
    const negSection = (nextHeadingIdx === -1 ? afterNeg : afterNeg.slice(0, nextHeadingIdx))
      .replace(/<!--[\s\S]*?-->/g, "")
      .trim();
    if (negSection.length < 20) {
      errors.push(
        "Section '## Before-Fix / Negative-Case Proof' must contain concrete negative-case / before-fix verification evidence (>= 20 chars)."
      );
    }
  }

  return errors;
}

export function validateDiff(diffText) {
  const errors = [];
  if (typeof diffText !== "string") {
    return errors;
  }

  let currentFile = "";
  const lines = diffText.split(/\r?\n/);

  for (let idx = 0; idx < lines.length; idx += 1) {
    const line = lines[idx];
    if (line.startsWith("+++ b/")) {
      currentFile = line.slice(6).trim();
      continue;
    }
    if (!line.startsWith("+") || line.startsWith("+++")) {
      continue;
    }
    const added = line.slice(1);
    const isSelfPolicyFile =
      currentFile.endsWith("verify-pr-evidence.mjs") ||
      currentFile.endsWith("verify-pr-evidence.test.mjs") ||
      currentFile.endsWith("rj_gamma_auth.py") ||
      currentFile.endsWith("test_rj_gamma_auth.py");
    const isDocFile = currentFile.endsWith(".md");
    const isTestFile =
      currentFile.includes("/tests/") ||
      currentFile.endsWith(".test.mjs") ||
      currentFile.endsWith(".test.ts") ||
      currentFile.endsWith("_test.py") ||
      path.basename(currentFile).startsWith("test_");
    const isWorkflowFile = currentFile.startsWith(".github/workflows/");
    const isApiRouteFile =
      (currentFile.includes("/api/") || currentFile.includes("/routes/")) &&
      !isTestFile &&
      !isSelfPolicyFile;

    // (d) Hidden test failures / bypasses
    if (!isSelfPolicyFile && !isDocFile) {
      if (/\b(?:it|test|describe)\.(?:skip|only)\s*\(/.test(added)) {
        errors.push(`Forbidden skipped/focused JS test in ${currentFile}: ${added.trim()}`);
      }
      if (/@pytest\.mark\.skip\b|pytest\.skip\s*\(/.test(added)) {
        errors.push(`Forbidden skipped pytest in ${currentFile}: ${added.trim()}`);
      }
      if (isWorkflowFile && /continue-on-error\s*:\s*true\b/i.test(added)) {
        errors.push(`Forbidden continue-on-error: true in workflow ${currentFile}: ${added.trim()}`);
      }
      if (isWorkflowFile && /\bpull_request_target\b/.test(added)) {
        errors.push(`Forbidden pull_request_target trigger in workflow ${currentFile}`);
      }
      if (!isTestFile && /\b(?:TODO|FIXME)\b/.test(added)) {
        errors.push(`Unresolved TODO/FIXME in added source line (${currentFile}): ${added.trim()}`);
      }
    }

    // (e) Spoofable raw identity/role headers trusted in API route handlers
    if (isApiRouteFile) {
      if (
        /headers\.get\(\s*["']x-actor-(?:roles|permissions|id)["']/i.test(added) ||
        /alias\s*=\s*["']x-actor-(?:roles|permissions|id)["']/i.test(added) ||
        /request\.headers\[\s*["']x-(?:actor-roles|actor-permissions|actor-id)["']\s*\]/i.test(added)
      ) {
        errors.push(
          `Spoofable raw identity/role header read in API route (${currentFile}): ${added.trim()}`
        );
      }
    }

    // (f) Non-cryptographic placeholder hashes (FNV-1a / MD5) in production code
    if (!isTestFile && !isSelfPolicyFile && !isDocFile) {
      if (
        /\b(?:2166136261|0x811c9dc5|fnv1a|fnv_1a)\b/i.test(added) ||
        /\bhashlib\.md5\s*\(|\bcreateHash\(\s*["']md5["']\s*\)/i.test(added)
      ) {
        errors.push(
          `Non-cryptographic placeholder hash (FNV-1a/MD5) detected in ${currentFile}: ${added.trim()}`
        );
      }
    }
  }

  return errors;
}

export function validateTestReport(reportObj, sourceLabel = "test-report") {
  const errors = [];
  if (!reportObj || typeof reportObj !== "object") {
    errors.push(`${sourceLabel}: report JSON is missing or not an object.`);
    return errors;
  }

  let total = 0;
  let passed = 0;
  let failed = 0;
  let skipped = 0;

  // Supports Vitest/Jest style, pytest-json-report style, or normalized RJ Gamma summary
  if (typeof reportObj.numTotalTests === "number") {
    total = reportObj.numTotalTests;
    passed = reportObj.numPassedTests ?? 0;
    failed = reportObj.numFailedTests ?? 0;
    skipped = (reportObj.numPendingTests ?? 0) + (reportObj.numTodoTests ?? 0);
  } else if (reportObj.summary && typeof reportObj.summary.total === "number") {
    total = reportObj.summary.total;
    passed = reportObj.summary.passed ?? 0;
    failed = (reportObj.summary.failed ?? 0) + (reportObj.summary.error ?? 0);
    skipped = (reportObj.summary.skipped ?? 0) + (reportObj.summary.xfailed ?? 0);
  } else if (typeof reportObj.total === "number") {
    total = reportObj.total;
    passed = reportObj.passed ?? 0;
    failed = reportObj.failed ?? 0;
    skipped = reportObj.skipped ?? 0;
  } else {
    errors.push(`${sourceLabel}: unrecognized JSON test report schema.`);
    return errors;
  }

  if (total <= 0) {
    errors.push(`${sourceLabel}: test report has 0 total tests (empty test run forbidden).`);
  }
  if (failed > 0) {
    errors.push(`${sourceLabel}: test report has ${failed} failed test(s).`);
  }
  if (skipped > 0) {
    errors.push(`${sourceLabel}: test report has ${skipped} skipped test(s) (skips forbidden).`);
  }
  if (passed !== total) {
    errors.push(`${sourceLabel}: passed (${passed}) does not equal total (${total}).`);
  }

  return errors;
}

function main() {
  let opts;
  try {
    opts = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(`[FAIL] ${err.message}`);
    process.exit(1);
  }

  if (!opts.prBody && !opts.diff && opts.testReports.length === 0) {
    console.error(
      "[FAIL] At least one of --pr-body, --diff, or --test-report must be provided."
    );
    process.exit(1);
  }

  const allErrors = [];

  if (opts.prBody) {
    if (!fs.existsSync(opts.prBody)) {
      allErrors.push(`PR body file not found: ${opts.prBody}`);
    } else {
      allErrors.push(...validatePrBody(fs.readFileSync(opts.prBody, "utf8")));
    }
  }

  if (opts.diff) {
    if (!fs.existsSync(opts.diff)) {
      allErrors.push(`Diff file not found: ${opts.diff}`);
    } else {
      allErrors.push(...validateDiff(fs.readFileSync(opts.diff, "utf8")));
    }
  }

  for (const reportPath of opts.testReports) {
    if (!fs.existsSync(reportPath)) {
      allErrors.push(`Test report file not found: ${reportPath}`);
      continue;
    }
    try {
      const parsed = JSON.parse(fs.readFileSync(reportPath, "utf8"));
      allErrors.push(...validateTestReport(parsed, reportPath));
    } catch (err) {
      allErrors.push(`Invalid JSON in test report ${reportPath}: ${err.message}`);
    }
  }

  if (allErrors.length > 0) {
    console.error("RJ Gamma PR Evidence & Policy Verification FAILED:");
    for (const err of allErrors) {
      console.error(`  - ${err}`);
    }
    process.exit(1);
  }

  console.log("RJ Gamma PR Evidence & Policy Verification PASSED.");
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main();
}
