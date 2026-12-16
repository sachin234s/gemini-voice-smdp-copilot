# Integration & End-to-End Testing Strategy

Because a live GSMA SM-DP+ and hardware HSM are not running locally—and CI runs should not burn GCP/Gemini credits—tests are structured into **4 deterministic offline layers** plus an **opt-in live Gemini smoke test**.

---

## 1. Test Pyramid & Coverage Targets

| Layer | Scope | External Dependencies | Command | Target Coverage |
|---|---|---|---|---|
| **Unit (`tests/unit/`)** | Redactor, HITL diff-hash policy, CERT-In hash chain, TCA ASN.1 curve validator, `BoundedTtlCache`, sliding-window rate limiter (`429`), pagination bounds (`422`), `AgentToolDispatcher`, HTTP `404`/`409`, pre-launch web routes (`/privacy.html`, `/terms.html`, `/robots.txt`, `/sitemap.xml`, `/favicon.ico`, custom HTML `404.html`) | None | `pytest tests/unit` | ≥ 95% |
| **Integration (`tests/integration/`)** | SM-DP+/TCA SQLite simulator (including persisted staged diffs & multi-scenario outages), `AutonomousNocInvestigator` dry-run reasoning, ECDSA crypto vault, FastAPI ASGI routes, WebSocket voice relay + barge-in | None (in-process ASGI + temp SQLite + Fake Live Session) | `pytest tests/integration` | ≥ 90% |
| **End-to-End (`tests/e2e/`)** | Full 4-turn noisy Bengaluru NOC workflow (WS audio -> tools -> exception -> Tier-3 MFA -> ES2+ release -> post-patch ES9+ verification -> cert rotation -> CERT-In audit) | None (full local stack) | `pytest tests/e2e` | Key critical path 100% |
| **Live Smoke (`@pytest.mark.live_gemini`)** | Real `gemini-3.8-live` (`v1beta` / Vertex AI `v1beta1`) session executing live `tool_call` and streaming post-tool audio/transcript | `GEMINI_API_KEY` or `USE_VERTEXAI=true` + `VERTEXAI_PROJECT` | `pytest -m live_gemini -v` | Pre-demo verification |

---

## 2. Detailed Integration Test Setup (4 Harnesses)

### Harness 1: SM-DP+ & TCA Sandbox Contract Integration (`tests/integration/test_smdp_tca_integration.py`)
- **Setup:** Temporary SQLite database initialized with schema + realistic Maharashtra `SGP.32` `ES9+` failure logs (`ERR_ECC_CURVE_MISMATCH: eUICC OS requires brainpoolP256r1, template uses secp256r1`) and `Karnataka 5G SA` base template.
- **Verification:** Tests querying circle/vendor failures, cloning the template with `BrainpoolP256r1`, validating ASN.1 DER structure metadata, and verifying `ES2+` order state transitions (`STAGED` -> `SIGNED` -> `RELEASED`).
- **Contract Portability:** Fixture abstraction (`SmdpProvisioningPort`) allows running the exact same assertions against a future real SM-DP+ REST adapter.

### Harness 2: Cryptographic Vault & 3-Tier HITL Gate (`tests/integration/test_hitl_crypto_gate.py`)
- **Setup:** Real `cryptography` ECDSA keys (`secp256r1` and `brainpoolP256r1`), `HitlPolicyEngine`, `CryptoVaultAdapter`, and `CertInHashChainAuditLogger`.
- **Fail-Closed Test Matrix:**
  1. Direct agent/tool call to `sign_and_release` without MFA token -> raises `PolicyViolationError` + writes blocked security event to CERT-In audit chain.
  2. Wrong L2 MFA PIN -> `403`, no token minted.
  3. Valid MFA PIN, then 1-byte mutation on staged template -> raises `TamperDetectedError` (`diff_sha256` mismatch).
  4. Replaying an already-consumed token -> raises `PolicyViolationError`.
  5. Expired token (`TTL > 120s`) -> raises `PolicyViolationError`.
  6. Happy path -> produces real verifiable ECDSA signature over the staged payload digest.

### Harness 3: Indian Security & Redaction Integration (`tests/integration/test_indian_security_redaction.py`)
- **Setup:** Injects synthetic raw telecom logs containing Indian `IMSI` (`40445...`), `+91-98...` `MSISDN`, 19-digit `ICCID`, `EID`, and 32-hex `Ki`/`OPc` secrets into the simulator log store and queries them through the **agent tool dispatcher**.
- **Verification:** Asserts zero raw PII or key substrings appear anywhere in the serialized JSON returned to Gemini, while tokenized identifiers remain consistent and the CERT-In audit chain passes `verify_chain()`.

### Harness 4: Gemini Live WebSocket Relay & Barge-In (`tests/integration/test_ws_voice_relay.py`)
- **Setup:** FastAPI `TestClient` WebSocket connection to `/ws/voice` wired to a `FakeLiveVoiceSession` (implementing `LiveVoiceSessionPort`) that emits `16kHz`/`24kHz` PCM frames, `tool_call` events, and `interrupted=True` signals.
- **Verification:** Confirms binary/base64 PCM round-trip, real-time tool execution trace emission (`query_es9_logs`, `stage_profile_diff`), `barge_in` queue flush signal when `interrupted=True` arrives, and frame-rate/text/audio payload guardrails (`MAX_WS_MESSAGES_PER_SEC`, `MAX_TEXT_CHARS`, `MAX_AUDIO_B64_CHARS`).

---

## 3. End-to-End (E2E) Testing Strategy

`tests/e2e/test_noc_workflow_e2e.py` exercises the entire application from the `/ws/voice` WebSocket entry point through REST `POST /api/hitl/approve` and `GET /api/audit`:
1. **Turn 1 (Hinglish/Kanglish Query):** Simulated voice session triggers `query_es9_logs(circle="Maharashtra", vendor="Vendor X")`. Verify scrubbed logs returned and latency telemetry emitted.
2. **Turn 2 (Mid-Sentence Barge-In + Correction):** Client sends interrupting audio -> `FakeLiveVoiceSession` emits `interrupted=True` -> relay sends `{"type": "barge_in"}` to clear audio buffer -> triggers `stage_profile_diff(source_template="KA_5G_SA_V3", target_circle="Maharashtra", target_vendor="Vendor X", curve="brainpoolP256r1")`.
3. **Turn 3 (Exception Detection + Spoken Read-Back):** Verify `NIST P-256` -> `BrainpoolP256r1` diff is staged (`status="AWAITING_HITL_MFA"`) with deterministic `diff_sha256` and cannot be released via voice.
4. **Turn 4 (Out-of-Band Tier-3 MFA Approval, Verification & Cert Rotation):** Client submits `POST /api/hitl/approve` with L2 MFA PIN -> receives single-use token -> executes release -> verifies ECDSA signature and `ES2+` state `RELEASED`. Next, runs `POST /api/smdp/verify-download` (confirming `SUCCESS` with `brainpoolP256r1`) and `POST /api/certs/vendor_x_euicc_signing_brainpool/rotate` (`180 days`), and verifies an intact CERT-In SHA-256 audit hash chain across all actions.
