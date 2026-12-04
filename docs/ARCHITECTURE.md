# Architecture & Extensibility Design

## 1. Design Philosophy

The **RSPM Voice NOC Co-Pilot** follows **Hexagonal Architecture (Ports & Adapters)** so that:
1. **No live SM-DP+ / HSM is required** for development, demoing, or automated CI testing.
2. **Swapping in a production GSMA SGP.22/SGP.32 SM-DP+ or PKCS#11 HSM** requires only implementing an adapter class against the typed `Protocol` interfaces in `src/rspm_voice_noc/ports/interfaces.py` and changing `RSPM_MODE`.
3. **Safety policies are deterministic code**, never LLM prompt instructions alone.

```mermaid
flowchart TD
    UI["NOC Split-Screen Console (WebAudio 16kHz PCM + Telemetry + Tier-3 MFA Gate)"]
    WS["FastAPI WebSocket Relay (/ws/voice) & REST API (/api/*)"]
    LIVE["Gemini 3.8 Live Session (google-genai native audio + NON_BLOCKING tools)"]
    RED["Deterministic PII & Secret Redaction Gateway"]
    POL["3-Tier HITL Policy Engine & Diff-Hash Token Binding"]
    PORTS["Typed Ports (SmdpProvisioningPort, TcaTemplatePort, CryptoVaultPort, AuditLogPort)"]
    SIM["Local Simulators (SQLite SM-DP+/eIM, TCA v3.3 ASN.1, ECDSA Vault, CERT-In Audit)"]
    PROD["Future Production Adapters (Java 21 SM-DP+ mTLS, PKCS#11 HSM, BigQuery asia-south1)"]

    UI <-->|PCM Audio + Control JSON| WS
    WS <-->|Audio + Tool Calls| LIVE
    WS --> POL
    POL --> RED
    RED --> PORTS
    PORTS --> SIM
    PORTS -.->|Swap via RSPM_MODE| PROD
```

---

## 2. Package Layout

| Module | Responsibility |
|---|---|
| `src/rspm_voice_noc/domain/` | Immutable Pydantic v2 models (`EsLogEntry`, `TcaTemplate`, `StagedProfileDiff`, `HitlApprovalToken`, `CertInAuditRecord`) and typed exceptions. |
| `src/rspm_voice_noc/ports/` | `typing.Protocol` contracts decoupling business logic from infrastructure. |
| `src/rspm_voice_noc/security/` | Deterministic Indian PII/key redactor, 3-Tier HITL policy + diff-hash MFA gate, and SHA-256 hash-chained CERT-In audit logger. |
| `src/rspm_voice_noc/adapters/` | Stateful SM-DP+ (`ES2+`/`ES9+`/`SGP.32 eIM`) simulator, TCA v3.3 template/curve engine, ECDSA (`NIST P-256` & `BrainpoolP256r1`) crypto vault, and DI container. |
| `src/rspm_voice_noc/voice/` | `gemini-3.8-live` session wrapper, `NON_BLOCKING` function declarations, policy-guarded tool dispatcher, and WebSocket relay with barge-in handling. |
| `src/rspm_voice_noc/api/` | FastAPI app factory, security headers middleware, REST routes for HITL approval & audit inspection, and static frontend serving. |

---

## 3. Extending to a Real SM-DP+ / HSM Later

To integrate a real GSMA SGP.22/SGP.32 SM-DP+ server (e.g., Java 21 / WildFly) and hardware HSM:
1. Implement `SmdpProvisioningPort` in `src/rspm_voice_noc/adapters/smdp_rest.py` using `httpx.AsyncClient` configured with GSMA CI mTLS client certificates.
2. Implement `CryptoVaultPort` in `src/rspm_voice_noc/adapters/pkcs11_vault.py` wrapping `python-pkcs11` or Google Cloud KMS (`asia-south1`).
3. Register the new adapter pair in `src/rspm_voice_noc/adapters/container.py` under `RSPM_MODE=production`.
4. Run the parameterized contract test suite (`tests/integration/test_smdp_tca_integration.py`) against the real endpoint to verify behavioral parity.
