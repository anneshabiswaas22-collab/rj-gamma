#!/usr/bin/env bash
set -euo pipefail

REPO="${1:-anneshabiswaas22-collab/rj-gamma}"
RULES_FILE="$(cd "$(dirname "$0")" && pwd)/main-rules.json"

echo "Installing GitHub branch protection ruleset on ${REPO} from ${RULES_FILE}..."
gh api \
  --method POST \
  -H "Accept: application/vnd.github+json" \
  "/repos/${REPO}/rulesets" \
  --input "${RULES_FILE}"

echo "Verifying active rulesets on ${REPO}:"
gh api -H "Accept: application/vnd.github+json" "/repos/${REPO}/rulesets" --jq '.[] | {id, name, enforcement}'
