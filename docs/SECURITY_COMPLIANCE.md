# Security Standards & Indian Regulatory Compliance

This system operates in a regulated **Indian Telecom & eSIM Provisioning (GSMA RSP)** context. Security controls are engineered as deterministic code gates.

---

## 1. Regulatory & Standards Mapping

| Standard / Regulation | Requirement | Implementation in Codebase |
|---|---|---|
| **India DPDP Act 2023** | Data minimization, purpose limitation, strict protection of subscriber personal data | `RedactionGateway` (`src/rspm_voice_noc/security/redactor.py`) deterministically scrubs `IMSI`, `+91` `MSISDN`, `ICCID`, `EID`, `Ki`, `OPc`, and bearer tokens before any data enters `gemini-3.8-live`. |
| **DoT / TRAI Data Localization** | Indian telecom subscriber logs and cryptographic roots stay within Indian borders | GCP deployment targets **`asia-south1` (Mumbai)**; zero raw subscriber PII or keys are transmitted outside the boundary. |
| **CERT-In Directions (2022)** | Tamper-evident logs, accurate NTP time sync, 180-day retention, incident traceability | `CertInHashChainAuditLogger` (`src/rspm_voice_noc/security/certin_audit.py`) logs UTC + IST ISO-8601 timestamps, correlation IDs, and chains every record via `SHA-256(prev_hash \|\| canonical_payload)` with streaming verification. |
| **GSMA SAS-SM & SGP.22/32** | Separation of duties, dual control for cryptographic key usage, ECC agility | Supports both `NIST P-256` (`secp256r1`) and `BrainpoolP256r1` (`brainpoolP256r1`); Tier-3 signing requires out-of-band L2 MFA approval. |
| **OWASP API & LLM Top 10** | Prevent prompt-injection privilege escalation, broken object/function auth, secret leaks | Gemini tool dispatcher validates strict Pydantic schemas and routes Tier-3 actions through `HitlPolicyEngine` (cannot be bypassed by voice/LLM arguments). |

---

## 2. 3-Tier Cryptographic HITL Gate (Defense Against Voice Prompt Injection)

| Tier | Operations | Gate Requirement |
|---|---|---|
| **Tier 1 — Autonomous Read** | `query_es9_logs`, `check_hsm_cert`, `list_tca_templates` | Automatic execution; all output scrubbed by `RedactionGateway`. |
| **Tier 2 — Sandbox Staging + Spoken Read-Back** | `stage_profile_diff` | Clones & validates `TCA` template in sandbox only; computes deterministic `diff_sha256` and instructs agent to read the exact diff aloud. |
| **Tier 3 — Hard Out-of-Band MFA Lock** | `sign_and_release_profile` | **Blocked from voice execution.** Requires out-of-band `POST /api/hitl/approve` with valid L2 MFA PIN (`hmac.compare_digest`), minting a **single-use, 120s TTL token bound to `(staging_id, diff_sha256)`**. |

### Why Diff-Hash Binding Matters
Even if an attacker compromises audio input or induces the model to modify template parameters after the engineer verbally agrees, changing **1 byte** of the staged `TCA ASN.1` payload invalidates `diff_sha256` and causes `HitlPolicyEngine` to fail closed with `TamperDetectedError`.

---

## 3. Operational Security Checklist

- **Credentials & Enterprise IAM:** `GEMINI_API_KEY` (Developer API mode) lives exclusively on the backend (`.env` / GCP Secret Manager); in **Vertex AI Enterprise mode (`USE_VERTEXAI=true`, `VERTEXAI_LOCATION=asia-south1`)**, Cloud Run authenticates via passwordless Workload Identity ADC with no static API key required. Browsers connect only to `/ws/voice` on the backend.
- **Constant-Time Verification:** MFA PINs are stored as salted `PBKDF2-HMAC-SHA256` digests and compared with `hmac.compare_digest`.
- **Security Headers & Rate Limiting:** FastAPI middleware attaches `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: strict-origin-when-cross-origin`, and enforces sliding-window rate limits (`SlidingWindowRateLimiter`: `120/min` reads, `30/min` MFA/write mutations) with `429` + `Retry-After` protection against MFA brute-forcing or API floods.
