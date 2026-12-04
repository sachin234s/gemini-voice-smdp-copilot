# RSPM Voice NOC Co-Pilot (Team Dynamic Creators)

**Voice-Driven Agentic Workflow Automation for Indian Telecom NOC & Field eSIM Operations**  
Built for **Build with Google Gemini (Hack2Skill)** using **Gemini 3.8 Live (`gemini-3.8-live`)**, **FastAPI**, **GSMA SGP.22/SGP.32**, and **TCA v3.3** concepts with **Indian security & regulatory compliance** (DPDP Act 2023, CERT-In 2022, DoT data localization, GSMA SAS-SM separation of duties).

---

## Key Capabilities

- **Code-Switched Native Audio (`16kHz` PCM -> `gemini-3.8-live` -> `24kHz` PCM):** Supports Hinglish and Kanglish (Kannada slang) with sub-second response and real-time mid-sentence barge-in.
- **Extensible Hexagonal Architecture:** Strict `Protocol` ports decouple the Voice Agent and Policy Engine from backend adapters (`SmdpProvisioningPort`, `TcaTemplatePort`, `CryptoVaultPort`, `AuditLogPort`). Runs out-of-the-box with stateful local simulators when no live SM-DP+ is available, and swaps to REST/PKCS#11/BigQuery adapters via configuration.
- **Zero-PII Deterministic Redaction:** Scrubs `IMSI`, `+91 MSISDN`, `ICCID`, `EID`, `Ki`, and `OPc` before any telemetry enters the Gemini context.
- **3-Tier Cryptographic HITL Gate:**
  1. **Tier 1 (Autonomous Read):** Query scrubbed `ES2+`/`ES9+` logs and check certificate expiry.
  2. **Tier 2 (Spoken Read-Back Staging):** Clone/validate `TCA v3.3` ASN.1 templates in a sandbox and compute a `diff_sha256`.
  3. **Tier 3 (Hard Out-of-Band L2 MFA Gate):** Voice alone cannot trigger signing. Requires out-of-band L2 MFA PIN verification bound to `(staging_id, diff_sha256)` before ECDSA (`NIST P-256` / `BrainpoolP256r1`) signing & simulated `ES2+` release.
- **CERT-In Tamper-Evident Audit Trail:** Append-only SHA-256 hash-chained audit logs with UTC + IST timestamps.

---

## Quick Start (Local)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Edit .env and set GEMINI_API_KEY=... (optional for offline/simulator mode)

uvicorn rspm_voice_noc.api.main:app --reload --port 8000
```

Open `http://127.0.0.1:8000` in Chrome/Edge (use headphones to avoid acoustic echo).

---

## Running Tests

```bash
# Default CI suite: unit + integration + E2E (no live Gemini API / SM-DP+ required)
pytest --cov=rspm_voice_noc

# Static analysis & formatting checks
ruff check src tests
mypy src

# Opt-in live Gemini Live API smoke test (consumes API quota)
GEMINI_API_KEY=your_key pytest -m live_gemini
```

---

## Documentation

- [Architecture & Hexagonal Ports](docs/ARCHITECTURE.md)
- [Security & Indian Regulatory Compliance](docs/SECURITY_COMPLIANCE.md)
- [Integration & End-to-End Testing Strategy](docs/TESTING_STRATEGY.md)
- [Architecture Decision Records](docs/ADR/)
