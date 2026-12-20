# RJ Gamma Engineering Incident & Root-Cause Catalog

This catalog records concrete defects identified during repository audits and the permanent automated controls installed to prevent recurrence.

## INC-001: Cross-PR Merge Conflict Cluster on Shared Core Wiring Files
- **Symptom**: Open PR #3 (`feat/issue-2-billing-credits`) modifies `servers/fastapi/api/main.py`, `servers/fastapi/api/middlewares.py`, and `servers/fastapi/services/database.py`. Feature branches editing the same three files trigger avoidable merge conflicts.
- **Why Earlier Process Missed It**: No shared-file ownership rule or v2 router isolation policy existed.
- **Permanent Prevention Control**: All v2 features mount exclusively via `servers/fastapi/api/v2/router.py` and initialize tables via `servers/fastapi/api/lifespan.py` (plus idempotent lazy table creation inside feature adapters). Protected paths are enforced in `CODEOWNERS`.

## INC-002: Spoofable Raw Identity & Role Headers in Unauthenticated API Handlers
- **Symptom**: Feature endpoints that read raw `X-Tenant-Id`, `X-Roles`, `X-Actor-Id`, or `X-Actor-Permissions` headers without verifying a signed server-side credential allow trivial tenant impersonation and privilege escalation.
- **Why Earlier Process Missed It**: Early vertical slices validated headers syntactically rather than cryptographically, and CI lacked a static diff scanner for raw header trust.
- **Permanent Prevention Control**:
  1. Centralized fail-closed guard in `servers/fastapi/api/v2/rj_gamma_auth.py` (verifies HMAC-SHA256 Bearer tokens, API keys, or verified session principals; rejects spoofed-only headers with `401` and header/tenant mismatches with `403`).
  2. `scripts/ci/verify-pr-evidence.mjs` fails CI if newly added API routes trust raw `x-actor-roles` / `x-actor-permissions` or bypass server-side credential verification.

## INC-003: Cross-Stack Schema Drift Between FastAPI, OpenAPI Contracts, and Next.js SDK
- **Symptom**: Independently authored OpenAPI/TypeScript types drifted from canonical FastAPI Pydantic models (`token_name`/`hex` vs `name`/`hex_value`, `kit_id` vs `resource_id`), causing silent runtime deserialization failures despite unit tests passing with mocked payloads.
- **Why Earlier Process Missed It**: Next.js SDK tests mocked API responses instead of round-tripping shared fixtures against the live FastAPI router.
- **Permanent Prevention Control**: Mandatory end-to-end contract fixture round-trip tests and strict schema alignment verified in `.github/workflows/rj-gamma-verification-gate.yml`.

## INC-004: Partial / Single-Layer Implementations Shipped Without Persistence or UI
- **Symptom**: Features delivered only backend schemas or in-memory dicts without normalized SQLModel tables, optimistic locking, cascading deletes, or accessible Next.js UI components.
- **Why Earlier Process Missed It**: No 4-layer vertical completion gate or PR evidence validator existed.
- **Permanent Prevention Control**: 4-layer completion standard in `docs/engineering/verification.md`, enforced via `.github/pull_request_template.md` and `scripts/ci/verify-pr-evidence.mjs`.

## INC-005: Non-Deterministic Process RSS Assertions in Shared CI Containers
- **Symptom**: Memory benchmark tests asserting raw `ru_maxrss <= 1.2 GB` can fail spuriously when pytest runs inside containers with pre-loaded ML libraries or shared tmpfs pages.
- **Why Earlier Process Missed It**: Memory checks did not measure the delta attributable to feature execution alongside `tracemalloc` peak.
- **Permanent Prevention Control**: Measure both `tracemalloc` peak allocation and `ru_maxrss` delta around feature execution.
