# GCP \$100 Credit Deployment Strategy (`asia-south1`, Mumbai)

This guide outlines a **cost-first, production-safe strategy** to deploy the **RSPM Telecom NOC Workbench** on Google Cloud Platform using a **\$100 GCP credit**, preserving Indian telecom data localization (`asia-south1`) and supporting bidirectional WebSockets (`/ws/voice`) without burning credits on idle infrastructure.

---

## 1. Credit-Preservation Strategy (What to Use vs. Avoid)

Always-on managed databases and VPC networking can consume \$100 in 2–3 weeks even with zero users. Start serverless and scale up only when needed:

| Component | Hackathon / Demo Phase (**Recommended First**) | Naive Setup (**Avoid on \$100 Credit**) | Why |
|---|---|---|---|
| **App Hosting** | **Cloud Run** (`--min-instances=0`, `512Mi`, `1 vCPU`) | Always-on GKE Autopilot/Standard cluster | Cloud Run scales to zero between demos (**~\$0–\$4/mo**) and includes generous monthly free-tier requests/vCPU-seconds. |
| **WebSockets (`/ws/voice`)** | Cloud Run `--session-affinity` + `--timeout=3600` | Default `300s` timeout without session affinity | Prevents mid-call disconnects during long Gemini 3.8 Live triage sessions. |
| **Secrets** | **Secret Manager** (`GEMINI_API_KEY`, `HITL_MFA_PIN_HASH`, `AUDIT_HMAC_SECRET`) | Secrets baked into container image or `.env` | Free tier covers 6 active secret versions and 10,000 accesses/month; keeps keys out of Git and images. |
| **Database** | Ephemeral/GCS-synced SQLite (`--max-instances=1`) **or** Cloud SQL `db-f1-micro` only when needed | HA Multi-Zone Cloud SQL PostgreSQL (~\$70+/mo) | Single Cloud Run instance (`max=1`) runs the WAL-hardened SQLite setup safely for demos at **~\$0/mo**. |
| **VPC / Egress** | Direct outbound HTTPS/WSS from Cloud Run | Serverless VPC Access + Cloud NAT (~\$40+/mo) | Connecting to `generativelanguage.googleapis.com` and `/cloudsql` Unix sockets needs **no** paid VPC NAT. |
| **Container Registry** | **Artifact Registry** (`asia-south1`) + cleanup policy (keep latest 3 tags) | Unbounded image history | Stays under the 0.5 GB free storage tier. |

**Estimated Phase 1 Monthly Burn:** **~\$1–\$6 / month** (leaves **>\$80+** of your \$100 credit available for live demos, optional pilot Postgres, or extended uptime).

---

## 2. Target Architecture on GCP (`asia-south1`)

```mermaid
flowchart TD
    ENG["NOC Engineer Browser (Desktop / Mobile HTTPS + WSS)"]
    CR["Cloud Run: rspm-voice-noc (asia-south1, session-affinity, timeout=3600)"]
    SM["Secret Manager (GEMINI_API_KEY, HITL_MFA_PIN_HASH, AUDIT_HMAC_SECRET)"]
    GCS["Cloud Storage Bucket (asia-south1, optional SQLite snapshot/archive)"]
    GEM["Gemini 3.8 Live API (v1beta WSS)"]

    ENG <-->|HTTPS / WSS| CR
    CR -->|Env Injection| SM
    CR <-->|Optional GCS Fuse / Backup| GCS
    CR <-->|Outbound WSS via API Key| GEM
```

---

## 3. Step-by-Step Deployment (Phase 1: Cloud Run Serverless Pilot)

### Step 1: Set Billing Budget Guardrails First
Before deploying anything, set **Cloud Billing Budgets & Alerts** at **\$10, \$25, \$50, and \$85** with email notifications so unexpected traffic never silently drains your credit.

### Step 2: Lock Down Production Security Variables
Never deploy to a public URL using the demo MFA PIN (`258096`). Generate a custom PIN hash and HMAC secret locally:

```bash
python3 -c 'import secrets; from rspm_voice_noc.config import hash_mfa_pin; print("MFA_HASH=" + hash_mfa_pin("<YOUR-STRONG-PIN>")); print("HMAC=" + secrets.token_hex(32))'
```

Store all three secrets in **Secret Manager (`asia-south1`)**:
- `gemini-api-key`
- `hitl-mfa-pin-hash`
- `audit-hmac-secret`

### Step 3: Included Container Files (`Dockerfile` & `.dockerignore`)
The repository already includes [Dockerfile](../Dockerfile) and [.dockerignore](../.dockerignore) configured with `python:3.12-slim`, a non-root user (`appuser`), and dynamic `PORT` binding (`${PORT:-8080}`). Both editable local runs and site-packages Docker installs resolve `frontend/` cleanly.

### Step 4: One-Command Build & Deploy in `asia-south1`

Either run [scripts/deploy_cloud_run.sh](../scripts/deploy_cloud_run.sh) directly (after cloning/opening in **Google Cloud Shell** or installing `gcloud` locally):

```bash
chmod +x scripts/deploy_cloud_run.sh
./scripts/deploy_cloud_run.sh "<YOUR_GCP_PROJECT_ID>" asia-south1
```

*(Note: When prompted for `GEMINI_API_KEY` and your custom `L2 MFA PIN`, `read -rsp` hides characters while you paste/type so secrets never appear in Cloud Shell history or recordings—just paste/type and press **Enter**. The script also automatically grants the default Compute/Cloud Build service account the `cloudbuild.builds.builder`, `storage.objectAdmin`, `artifactregistry.writer`, and `logging.logWriter` roles needed on new GCP projects and retries Cloud Build once if IAM propagation takes ~15s.)*

Or run the equivalent manual `gcloud` commands:

```bash
export PROJECT_ID="your-gcp-project-id"
export REGION="asia-south1"

gcloud config set project "$PROJECT_ID"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com cloudbuild.googleapis.com

# Create regional Docker repo (once)
gcloud artifacts repositories create rspm-noc \
  --repository-format=docker \
  --location="$REGION"

# Build & push via Cloud Build
gcloud builds submit --tag "$REGION-docker.pkg.dev/$PROJECT_ID/rspm-noc/workbench:v1"

# Deploy with WebSocket session affinity, 60m timeout, and cost-safe instance bounds
gcloud run deploy rspm-voice-noc \
  --image="$REGION-docker.pkg.dev/$PROJECT_ID/rspm-noc/workbench:v1" \
  --region="$REGION" \
  --platform=managed \
  --memory=512Mi \
  --cpu=1 \
  --min-instances=0 \
  --max-instances=1 \
  --concurrency=40 \
  --timeout=3600 \
  --session-affinity \
  --set-env-vars="RSPM_MODE=simulator,GCP_REGION=asia-south1,RATE_LIMIT_READ_PER_MIN=120,RATE_LIMIT_WRITE_PER_MIN=30" \
  --set-secrets="GEMINI_API_KEY=gemini-api-key:latest,HITL_MFA_PIN_HASH=hitl-mfa-pin-hash:latest,AUDIT_HMAC_SECRET=audit-hmac-secret:latest" \
  --allow-unauthenticated
```

After deployment prints your URL (`https://rspm-voice-noc-xxxxx-el.a.run.app`), update `ALLOWED_ORIGINS` on Cloud Run to lock CORS strictly to that origin:

```bash
gcloud run services update rspm-voice-noc \
  --region="$REGION" \
  --update-env-vars="ALLOWED_ORIGINS=https://rspm-voice-noc-xxxxx-el.a.run.app"
```

### Enterprise Option: Switch Cloud Run to Passwordless Vertex AI (`asia-south1`)
Instead of a static `GEMINI_API_KEY`, enable the Vertex AI / Agent Platform API (`aiplatform.googleapis.com`), grant the Cloud Run runtime service account `roles/aiplatform.user`, and switch the service env vars to Vertex AI Enterprise mode:

```bash
gcloud services enable aiplatform.googleapis.com --project="$PROJECT_ID"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$(gcloud run services describe rspm-voice-noc --region=$REGION --format='value(spec.template.spec.serviceAccountName)')" \
  --role="roles/aiplatform.user"

gcloud run services update rspm-voice-noc \
  --region="$REGION" \
  --update-env-vars="USE_VERTEXAI=true,VERTEXAI_PROJECT=$PROJECT_ID,VERTEXAI_LOCATION=asia-south1"
```

---

## 4. Phased Scaling Roadmap Within & Beyond \$100

1. **Phase 1 — Live Hackathon / Stakeholder Demos (~\$1–\$6/mo):**
   - Keep `--min-instances=0` normally; temporarily set `--min-instances=1` only during a live demo window (eliminates ~2–3s cold start, costs ~\$0.05/hour while active).
   - Restrict access if idle via `--no-allow-unauthenticated` + `gcloud run services proxy` (`127.0.0.1:8080`), or keep `--allow-unauthenticated` during judging and rely on `SlidingWindowRateLimiter` + custom `HITL_MFA_PIN_HASH`.
2. **Phase 2 — Persistent Multi-Operator Pilot (~\$20–\$45/mo):**
   - Enable `--max-instances=3` and attach **Cloud SQL PostgreSQL (`db-f1-micro` / zonal)** via `--add-cloudsql-instances` (free Unix socket, no VPC connector cost) plus **Cloud Storage (`asia-south1`)** for CERT-In audit snapshots.
   - Add **Identity-Aware Proxy (IAP)** / Google Sign-In in front of the workbench so only authorized NOC engineers can initiate Gemini Live sessions.
3. **Phase 3 — Carrier Production (`asia-south1` Enterprise):**
   - Implement `RSPM_MODE=production` adapters (`SmdpProvisioningPort` mTLS + `Cloud HSM / PKCS#11`), BigQuery partitioned `ES9+/eIM` telemetry, Memorystore Redis MFA locking, and 180-day WORM audit compliance.

---

## 5. Automated CI/CD (GitHub Actions + Keyless GCP OIDC)

[`.github/workflows/ci-cd.yml`](../.github/workflows/ci-cd.yml) automates testing and zero-downtime deployment:
- **CI (Every push & PR to `main`):** Installs `.[dev]`, runs `pytest --cov=rspm_voice_noc` (`>=85%` coverage gate), `ruff check src tests`, `mypy src`, and `bash -n` on deployment scripts.
- **CD (Push to `main`, once OIDC variables are added):** Builds & pushes the Docker image inside the GitHub runner (saving GCP Cloud Build minutes), deploys a new Cloud Run revision in `asia-south1` reusing Secret Manager secrets, and verifies `${SERVICE_URL}/health`.

### One-Time OIDC Setup (Keyless, Zero JSON Keys)
1. Run in Google Cloud Shell:
   ```bash
   git pull origin main
   chmod +x scripts/setup_github_oidc.sh
   ./scripts/setup_github_oidc.sh "<YOUR_GCP_PROJECT_ID>" "sachin234s/gemini-voice-smdp-copilot"
   ```
2. Copy the 3 printed values (`GCP_PROJECT_ID`, `GCP_WIF_PROVIDER`, `GCP_SERVICE_ACCOUNT`) into GitHub:
   **Repository → Settings → Secrets and variables → Actions → Variables → New repository variable**.

---

## 6. Setting Up Billing Usage Alerts (Protecting Your \$100 Credit)

1. In GCP Console, open **Billing → Budgets & alerts** (`https://console.cloud.google.com/billing/budgets`) and click **Create Budget**.
2. **Scope:** Name `rspm-credit-guard`, Time range **Monthly** (or Custom matching your credit validity), Projects: select your project, Services: **All services**.
3. **Amount — CRITICAL Setting for Credits:**
   - Target amount: **`$100`** (or **`$80`** to keep a buffer).
   - **Uncheck** *"Discounts & promotions / Credits"* (so the budget tracks **gross cost before credits**!). If you leave credits applied, net cost reads `\$0` until your \$100 credit is completely exhausted—meaning threshold alerts wouldn't fire early.
4. **Actions (Threshold Rules):**
   - Add thresholds at **`10%` (`$10`)**, **`25%` (`$25`)**, **`50%` (`$50`)**, **`85%` (`$85`)**, and **`100%` (`$100`)** on **Actual** spend (plus optionally **`90%` Forecasted**).
   - Check **Email alerts to billing admins and users**, then click **Finish**.

---

## 7. Pre-Expiry Cleanup Script (`scripts/cleanup_gcp.sh`)

To tear down the Cloud Run service, Artifact Registry repository, and Secret Manager secrets cleanly before your hackathon credit expires:

```bash
chmod +x scripts/cleanup_gcp.sh
./scripts/cleanup_gcp.sh gemini-voice-smdp-copilot asia-south1
```

