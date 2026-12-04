# ADR-002: Deterministic Diff-Hash Bound 3-Tier HITL Gate

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
In GSMA SAS-SM environments, an unverified voice command or audio prompt-injection attack must never be able to trigger HSM profile signing (`PKCS#11`/`PKCS#12`) or live `ES2+` profile release.

## Decision
Enforce a 3-Tier Policy Engine in Python code:
1. **Tier 1:** Read-only tools (`query_es9_logs`, `check_hsm_cert`) pass through `RedactionGateway`.
2. **Tier 2:** Staging tools (`stage_profile_diff`) produce a canonical `diff_sha256` and require spoken read-back.
3. **Tier 3:** Signing (`sign_and_release_profile`) is rejected at the tool layer unless accompanied by a single-use, 120s-TTL out-of-band MFA token minted via `POST /api/hitl/approve` and bound to `(staging_id, diff_sha256)`.

## Consequences
- Voice-only prompt injection fails closed (`PolicyViolationError`).
- Post-approval payload tampering fails closed (`TamperDetectedError`).
