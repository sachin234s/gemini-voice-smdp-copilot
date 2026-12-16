# RSPM Voice NOC Workbench (Team Dynamic Creators)

**Voice-Driven Agentic Workflow Automation for Indian Telecom NOC & Field eSIM Operations**  
Built for **Build with Google Gemini (Hack2Skill)** using **Gemini 3.8 Live (`gemini-3.8-live`)**, **FastAPI**, **GSMA SGP.22/SGP.32**, and **TCA v3.3** concepts with **Indian security & regulatory compliance** (DPDP Act 2023, CERT-In 2022, DoT data localization, GSMA SAS-SM separation of duties).

---

## Key Capabilities

- **Code-Switched Native Audio (`16kHz` PCM -> `gemini-3.8-live` -> `24kHz` PCM):** Supports Hinglish and Kanglish (Kannada slang) with dedicated `24kHz` playback, native-to-`16kHz` mic resampling, **Echo Guard** (prevents laptop speaker feedback loops), and full-duplex barge-in on headphones.
- **Interactive 4-Tab Telecom NOC Workbench:**
  1. **Production Logs & RCA:** Filterable `ES2+` / `ES9+` / `eIM` table, multi-scenario incident switcher (`Compound Curve + Cert Risk` vs `Canary NVM Regression`), root-cause diagnosis, and 1-click remediation.
  2. **TCA Sandbox & Tier-3 MFA Gate:** SQLite-persisted template customizer, side-by-side diff table, out-of-band L2 MFA PIN approval, and **post-patch `ES9+` verification download** to mark incidents resolved.
  3. **HSM Certs & CERT-In Audit:** Actionable certificate rotation (`+180d`) and tamper-evident SHA-256 hash-chained audit table.
  4. **AI Tool Trace & Autonomous Reasoning:** Visual **Think → Probe → Dry-Run Tournament → Plan** timeline (`Autonomous Plan →`) plus live Gemini tool call latencies and scrubbed payloads.
- **Extensible Hexagonal Architecture:** Strict `Protocol` ports decouple the Voice Agent and Policy Engine from backend adapters (`SmdpProvisioningPort`, `TcaTemplatePort`, `CryptoVaultPort`, `AuditLogPort`). Runs out-of-the-box with stateful local simulators when no live SM-DP+ is available.
- **Zero-PII Deterministic Redaction & 3-Tier HITL Safety:** Scrubs `IMSI`, `+91 MSISDN`, `ICCID`, `EID`, `Ki`, and `OPc` before Gemini sees telemetry, and binds Tier-3 HSM signing to an out-of-band MFA token + `diff_sha256`.
- **Production Web Polish & Compliance UX:** Custom HTML `404.html`, dedicated `privacy.html` (Zero-Cookie DPDP Act 2023 notice) & `terms.html` pages, `robots.txt`, `sitemap.xml`, Open Graph + favicon assets, inline form validation & button loading states, incident confirmation cards, and a sticky mobile quick-action bar.
- **High-Volume Anti-Crash Guardrails & Hover Onboarding:** SQLite WAL + composite indexes, `BoundedTtlCache`, `SlidingWindowRateLimiter` (`429` protection), streaming audit chain verification, strict query/WS/DOM buffer caps, mobile-responsive stacked card tables, collapsible panels/traces, dismissible error cards (`×`), and interactive hover tooltips on every badge, stepper, and tab.

---

## Quick Start (Local)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Edit .env and set GEMINI_API_KEY=... OR USE_VERTEXAI=true + VERTEXAI_PROJECT=... (optional for offline/simulator mode)

uvicorn rspm_voice_noc.api.main:app --host 127.0.0.1 --port 8010
```

Open `http://127.0.0.1:8010` in Chrome/Edge. See the [User Guide](docs/USER_GUIDE.md) for step-by-step usage (default simulator L2 MFA PIN: `258096`).

---

## Running Tests & Quality Checks

```bash
# Default CI suite: unit + integration + E2E (no live Gemini API / SM-DP+ required)
pytest --cov=rspm_voice_noc

# Static analysis & type checks
ruff check src tests
mypy src

# Opt-in live Gemini 3.8 Live smoke test (reads GEMINI_API_KEY from env or .env)
pytest -m live_gemini -v
```

---

## Documentation & Presentations

- **[User Guide (What the App Does & How to Use It)](docs/USER_GUIDE.md)**
- **[GCP \$100 Credit Deployment Strategy (`asia-south1`)](docs/GCP_DEPLOYMENT_STRATEGY.md)** (uses [Dockerfile](Dockerfile), [.dockerignore](.dockerignore), [deploy_cloud_run.sh](scripts/deploy_cloud_run.sh), and [GitHub Actions CI/CD](.github/workflows/ci-cd.yml))
- [Architecture & Hexagonal Ports](docs/ARCHITECTURE.md)
- [Security & Indian Regulatory Compliance](docs/SECURITY_COMPLIANCE.md)
- [Integration & End-to-End Testing Strategy](docs/TESTING_STRATEGY.md)
- [Architecture Decision Records](docs/ADR/)
- Pitch decks (`presentations/project_ppt.pptx`), demo script ([DEMO_SCRIPT.md](presentations/demo/DEMO_SCRIPT.md)), and narrated walkthrough demo (`presentations/demo/rspm_noc_demo.mp4` / `.wav`) are stored in `presentations/`.
