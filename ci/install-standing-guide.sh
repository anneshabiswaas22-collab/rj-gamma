#!/usr/bin/env bash
set -euo pipefail

REPO="${1:-anneshabiswaas22-collab/rj-gamma}"
BODY_FILE="$(cd "$(dirname "$0")" && pwd)/standing-guide-issue.md"
TITLE="[Governance] Standing Engineering Standards & Verification Gate"

EXISTING_NUM="$(gh issue list --repo "${REPO}" --state open --search "\"${TITLE}\" in:title" --json number --jq '.[0].number // empty')"

if [ -n "${EXISTING_NUM}" ]; then
  echo "Updating existing standing governance issue #${EXISTING_NUM}..."
  gh issue edit "${EXISTING_NUM}" --repo "${REPO}" --body-file "${BODY_FILE}"
  ISSUE_NUM="${EXISTING_NUM}"
else
  echo "Creating standing governance issue..."
  URL="$(gh issue create --repo "${REPO}" --title "${TITLE}" --body-file "${BODY_FILE}")"
  ISSUE_NUM="${URL##*/}"
fi

echo "Pinning issue #${ISSUE_NUM} on ${REPO}..."
gh issue pin "${ISSUE_NUM}" --repo "${REPO}"
