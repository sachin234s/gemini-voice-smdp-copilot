# Architecture & Extensibility Design

## 1. Design Philosophy

The **RSPM Telecom NOC Workbench** follows **Hexagonal Architecture (Ports & Adapters)** so that:
1. **No live SM-DP+ / HSM is required** for development, demoing, or automated CI testing.
2. **Swapping in a production GSMA SGP.22/SGP.32 SM-DP+ or PKCS#11 HSM** requires only implementing an adapter class against the typed `Protocol` interfaces in `src/rspm_voice_noc/ports/interfaces.py` and changing `RSPM_MODE`.
3. **Safety policies are deterministic code**, never LLM prompt instructions alone.

```mermaid
flowchart TD
    UI["4-Tab Telecom NOC Workbench (WebAudio 16kHz Mic + 24kHz Playback + Echo Guard + Tier-3 MFA)"]
    WS["FastAPI WebSocket Relay (/ws/voice) & REST API (/api/*)"]
    LIVE["Gemini 3.8 Live Session (google-genai v1beta multi-turn + NON_BLOCKING tools)"]
    RED["Deterministic PII & Secret Redaction Gateway"]
    POL["3-Tier HITL Policy Engine & Diff-Hash Token Binding"]
    PORTS["Typed Ports (SmdpProvisioningPort, TcaTemplatePort, CryptoVaultPort, AuditLogPort)"]
    SIM["Local Simulators (SQLite SM-DP+/eIM, TCA v3.3 ASN.1, ECDSA Vault, CERT-In Audit)"]
    PROD["Future Production Adapters (Java 21 SM-DP+ mTLS, PKCS#11 HSM, BigQuery asia-south1)"]

    UI <-->|16kHz/24kHz PCM + Control JSON| WS
    WS <-->|v1beta WSS Audio + Tool Calls| LIVE
    WS --> POL
    POL --> RED
    RED --> PORTS
    PORTS --> SIM
    PORTS -.->|Swap via RSPM_MODE| PROD
```

---

## 2. Key Technical Details

### Voice Pipeline (`frontend/app.js` + `src/rspm_voice_noc/voice/`)
- **Browser Audio Isolation:** Uses separate `micCtx` (native hardware rate linearly resampled to exact `16000 Hz` Int16 mono PCM, routed through a `0`-gain node) and `playCtx` (`24000 Hz` output), plus `echoCancellation` and **Echo Guard** to prevent laptop speaker feedback loops.
- **Gemini Live `v1beta` Multi-Turn Loop (`gemini_live.py`):** Explicitly pins `http_options=types.HttpOptions(api_version="v1beta")` and wraps `session.receive()` in a multi-turn loop so post-`tool_call` spoken responses stream cleanly across turns.

### Package Layout

| Module | Responsibility |
|---|---|
| `src/rspm_voice_noc/domain/` | Immutable Pydantic v2 models (`EsLogEntry`, `TcaTemplate`, `StagedProfileDiff`, `HitlApprovalToken`, `CertInAuditRecord`) and typed exceptions. |
| `src/rspm_voice_noc/ports/` | `typing.Protocol` contracts decoupling business logic from infrastructure. |
| `src/rspm_voice_noc/security/` | Deterministic Indian PII/key redactor, 3-Tier HITL policy + diff-hash MFA gate, and SHA-256 hash-chained CERT-In audit logger. |
| `src/rspm_voice_noc/adapters/` | Stateful SM-DP+ (`ES2+`/`ES9+`/`SGP.32 eIM` + verification download) simulator, TCA v3.3 template/curve engine, ECDSA (`NIST P-256` & `BrainpoolP256r1`) vault + cert rotation, and DI container. |
| `src/rspm_voice_noc/voice/` | `gemini-3.8-live` session wrapper, `NON_BLOCKING` function declarations, policy-guarded tool dispatcher, and WebSocket relay with barge-in handling. |
| `src/rspm_voice_noc/api/` | FastAPI app factory, security headers middleware, REST routes (`/api/logs`, `/api/templates`, `/api/staged`, `/api/hitl/*`, `/api/smdp/verify-download`, `/api/certs/*/rotate`, `/api/audit`), and static frontend mount. |

---

## 3. Extending to a Real SM-DP+ / HSM Later

To integrate a real GSMA SGP.22/SGP.32 SM-DP+ server (e.g., Java 21 / WildFly) and hardware HSM:
1. Implement `SmdpProvisioningPort` in `src/rspm_voice_noc/adapters/smdp_rest.py` using `httpx.AsyncClient` configured with GSMA CI mTLS client certificates.
2. Implement `CryptoVaultPort` in `src/rspm_voice_noc/adapters/pkcs11_vault.py` wrapping `python-pkcs11` or Google Cloud KMS (`asia-south1`).
3. Register the new adapter pair in `src/rspm_voice_noc/adapters/container.py` under `RSPM_MODE=production`.
4. Run the parameterized contract test suite (`tests/integration/test_smdp_tca_integration.py`) against the real endpoint to verify behavioral parity.
