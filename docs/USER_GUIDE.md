# User Guide — RSPM Telecom NOC Workbench

## 1. What This Application Does

The **RSPM Telecom NOC Workbench** is a voice-driven operational co-pilot and eSIM provisioning console for **Indian Telecom NOC support engineers** and **Field IoT deployment engineers**.

During a live eSIM outage (for example, `GSMA SGP.32` IoT or `SGP.22` consumer profile download failures), engineers normally waste time grepping raw `ES2+` / `ES9+` / `eIM` logs, checking HSM certificate expiry, editing `TCA v3.3` ASN.1 profile templates, and coordinating cryptographic signing.

This application unifies the entire workflow into one safe workbench:
1. **Speak or Type Naturally in Hinglish, Kanglish, or English:** Powered by **Gemini 3.8 Live** (`gemini-3.8-live`) over bidirectional `16kHz / 24kHz` native audio WebSockets.
2. **Automatic DPDP PII & Key Redaction:** Subscriber identifiers (`IMSI`, `+91 MSISDN`, `ICCID`, `EID`) and SIM secrets (`Ki`, `OPc`) are deterministically scrubbed/tokenized **before** any log data reaches the AI model.
3. **Interactive NOC Workbench (4 Operational Tabs):** Inspect live scrubbed failures, see root-cause diagnosis, clone & diff `TCA` templates in a sandbox, approve cryptographic signing out-of-band, verify the fix with a simulated `ES9+` download, rotate expiring certificates, and audit every action in a **CERT-In SHA-256 hash-chained log**.
4. **3-Tier Human-in-the-Loop (HITL) Safety:** Voice commands can diagnose and stage sandbox changes, **never** sign or release live profiles without out-of-band L2 MFA PIN verification bound to the exact staged diff hash (`diff_sha256`).

---

## 2. Screen Overview

- **Top Command Bar (Hover any pill for full explanation):**
  - **WebSocket Status Dot:** Grey in standby (connects on-demand when mic/prompt starts); glowing green during an active Gemini Live audio session.
  - **Incident Status Pill (`INC-MH-811`):** Shows `ACTIVE OUTAGE (N Failed)` until a patched template passes verification download, then turns `RESOLVED (Verified)`.
  - **Compliance & Telemetry Badges (Hover any badge for details):**
    - `asia-south1 • Zero-PII (simulator)`: Indicates the Indian GCP data-residency region (`asia-south1` / Mumbai), active deterministic PII/key scrubbing (`IMSI`, `ICCID`, `EID`, `MSISDN`, `Ki`), and active runtime mode (`simulator` vs `production`).
    - `Audio Latency: -- ms`: Live round-trip time from end of your voice/text turn to the first Gemini 3.8 Live spoken audio chunk arriving back (`-- ms` until a live voice turn completes).
    - `CERT-In Chain: VERIFIED (N)`: Live SHA-256 hash-chain integrity check across all `N` append-only UTC+IST audit events in `certin_audit.sqlite`; click to jump directly to **Tab 3**.
- **4-Step Resolution Stepper:** Tracks live progress across `1. Diagnose ES9+ Failures` → `2. Stage TCA Curve Patch` → `3. Tier-3 L2 MFA Sign-Off` → `4. Verify ES9+ Download`.
- **Left Column — Voice Co-Pilot:** Status pill (**`Ready (Standby)`** when API key is configured and awaiting mic/prompt, switching to **`Connecting...`** → **`Live WSS`** during streaming, or **`No API Key`** if `.env` lacks a key), **`−`/`+` Collapse toggle** (great on mobile screens), **`Clear Errors`** button, mic controls, live VU level meter, **Echo Guard** toggle, quick Hinglish/Kanglish prompt chips, text box, and clean conversational transcript with per-error **Collapse (`−`)** and **Dismiss (`×`)** buttons.
- **Footer, Mobile Quick-CTA & Legal Pages:** Access [Privacy & Zero-Cookie Notice](/privacy.html), [Terms & 3-Tier HITL](/terms.html), and support links in the footer. On phones (`<= 680px`), a sticky bottom bar gives 1-thumb access to **`Start Mic`**, **`MFA Gate`**, and **`Logs`**.
- **Right Workspace — 4 Interactive Tabs (Mobile-Responsive):**
  1. `1. Production Logs & RCA` (renders as compact stacked cards on mobile phones)
  2. `2. TCA Sandbox & Tier-3 MFA Gate` (shows inline field validation errors, button loading states, and an Incident Resolution Confirmation box once ES9+ verification succeeds)
  3. `3. HSM Certs & CERT-In Audit`
  4. `4. AI Tool Trace` (each trace card supports collapsible JSON details and `×` removal)

---

## 3. Step-by-Step: How to Resolve a Live Outage

### Option A — Using Voice (`Start Live Mic`) or Text Prompts
1. **Configure Gemini credentials** in `.env`: set `GEMINI_API_KEY=...` (Developer API) **or** set `USE_VERTEXAI=true`, `VERTEXAI_PROJECT=<your-gcp-project>`, `VERTEXAI_LOCATION=asia-south1` (Vertex AI Enterprise ADC), then open `http://127.0.0.1:8010`.
2. **Check Echo Guard before clicking `Start Live Mic`:**
   - **Using laptop speakers (no headphones):** Keep **`Echo Guard` CHECKED** (default). It pauses mic upload while Gemini speaks so Gemini does not hear its own voice and repeat itself.
   - **Using headphones (for mid-sentence barge-in):** You can **uncheck `Echo Guard`** to interrupt Gemini mid-sentence.
3. Click **`Start Live Mic`** (watch the green VU level bar respond to your voice) or click a **Quick NOC Prompt** chip / type into the input box:
   - *Turn 1 (Diagnose):* `"Bhai, Maharashtra Vendor X ke ES9+ failures check karo"`  
     Gemini calls `query_es9_logs`, inspects the scrubbed logs, identifies **Error `8.1.1`** (`Vendor X eUICC v4.2-IoT requires brainpoolP256r1`, whereas `MH_IOT_V2` uses `secp256r1`), and may automatically stage a fix or explain it aloud.
   - *Turn 2 (Stage Sandbox Patch):* `"Karnataka KA_5G_SA_V3 template Maharashtra Vendor X ke liye brainpoolP256r1 pe stage karo"`  
     Gemini calls `stage_profile_diff`, reads back the staged template (`MA_5G_IOT_VENDORX_V3`) and curve switch, and switches you to **Tab 2**.
4. **Tier-3 Out-of-Band L2 MFA Sign-Off (Tab 2):**
   - Review the **Side-by-Side Diff Table** (`secp256r1` → `brainpoolP256r1`, `Diff SHA-256`).
   - Enter the L2 MFA PIN (default demo PIN: **`258096`**) and click **`Approve & Sign HSM`**.
   - The backend verifies the PIN, checks that the staged diff hash was not tampered with, signs with `BrainpoolP256r1` ECDSA, and issues a simulated `ES2+` release order (`ES2_REL_...`).
5. **Verify the Fix (`Run Post-Patch ES9+ Verification Download`):**
   - Click **`Run Post-Patch ES9+ Verification Download`** inside the green release box (or test any template from the catalog).
   - A simulated `ES9+/eIM` download runs against `MA_5G_IOT_VENDORX_V3`, records a **`SUCCESS`** entry in Tab 1, and flips the top incident pill to **`INC-MH-811 • RESOLVED (Verified)`**.

### Option B — Autonomous Agent Investigation & Multi-Scenario Testing (No Mic Needed)
- Click **`Autonomous Plan →`** at the top-right of the tabs bar (or the **`Autonomous Root Cause + Plan`** chip) to watch the agent autonomously eliminate unaffected vendors, flag `<48h` HSM cert expiry as a compound risk, run a counter-factual dry-run rejecting incompatible templates (`DL_LEGACY_4G_V1`, `MH_IOT_V2`), and stage `MA_5G_IOT_VENDORX_V3` in Tab 4.
- In **Tab 1**, switch **Outage Scenario** to **`2. Canary NVM Regression (8.2.4)`** and click **Load Scenario**, then click **`Autonomous Plan →`** to watch the agent reject forward curve patches and recommend an emergency rollback to `MH_IOT_V2`.
- Or click **`Run Guided 4-Turn Demo`**, **`Stage Brainpool Patch →`**, / **`Fix Curve →`** directly in **Tab 1**, then complete Step 4 (`258096`) and Step 5 above.

---

## 4. Managing Certificates & Audits (Tab 3)
- **HSM / PKCS#12 Certificate Health:** View certificate alias, keystore (`HSM PKCS#11` or `PKCS#12`), ECC curve, and remaining days. When `vendor_x_euicc_signing_brainpool` shows a 48-hour rotation warning, click **`Rotate Certificate (+180d)`** to renew it for 180 days and record the rotation in the audit trail.
- **CERT-In (2022) Audit Log:** Inspect every `TIER1`, `TIER2`, and `TIER3` action with IST timestamps and SHA-256 chain hashes.

---

## 5. Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `GEMINI_API_KEY is not configured` or `No Vertex Project` | Set `GEMINI_API_KEY=...` in `.env`, **or** set `USE_VERTEXAI=true` + `VERTEXAI_PROJECT=...`, and restart `uvicorn`. |
| Gemini repeats answers or cuts itself off | Enable **`Echo Guard`** when using laptop speakers, or wear headphones before unchecking it. |
| `403 Invalid L2 MFA PIN` | Use the configured PIN (demo default is `258096`). |
| `429 Rate Limit` message | Slow down rapid retries (`120/min` read, `30/min` write/MFA cap) and wait for `Retry-After`. |
| `404` or old UI after updating files | Hard-refresh the browser (`Cmd+Shift+R` / `Ctrl+Shift+R`) to reload static JS/CSS. |
