#!/usr/bin/env bash
# Deploy RSPM Telecom NOC Workbench to Google Cloud Run (asia-south1) using minimal credit burn.
set -euo pipefail

PROJECT_ID="${1:-${GCP_PROJECT_ID:-}}"
REGION="${2:-asia-south1}"
SERVICE_NAME="rspm-voice-noc"
REPO_NAME="rspm-noc"

if [[ -z "$PROJECT_ID" ]]; then
  echo "Usage: ./scripts/deploy_cloud_run.sh <GCP_PROJECT_ID> [REGION=asia-south1]"
  exit 1
fi

if ! command -v gcloud >/dev/null 2>&1; then
  echo "ERROR: gcloud CLI is not installed. Run from Google Cloud Shell or install google-cloud-sdk."
  exit 1
fi

# Read GEMINI_API_KEY from environment or local .env without echoing its value.
GEMINI_KEY="${GEMINI_API_KEY:-}"
if [[ -z "$GEMINI_KEY" && -f ".env" ]]; then
  GEMINI_KEY="$(grep -E '^GEMINI_API_KEY=' .env | tail -n 1 | cut -d '=' -f 2- | tr -d '\r' | sed -E 's/^["'"'"']|["'"'"']$//g' || true)"
fi
if [[ -z "$GEMINI_KEY" ]]; then
  read -rsp "Enter GEMINI_API_KEY (hidden): " GEMINI_KEY
  echo ""
fi
if [[ -z "$GEMINI_KEY" ]]; then
  echo "ERROR: GEMINI_API_KEY cannot be empty."
  exit 1
fi

MFA_PIN="${L2_MFA_PIN:-}"
if [[ -z "$MFA_PIN" ]]; then
  read -rsp "Enter production L2 MFA PIN (6-16 chars, hidden): " MFA_PIN
  echo ""
fi
if [[ ${#MFA_PIN} -lt 4 ]]; then
  echo "ERROR: L2 MFA PIN must be at least 4 characters."
  exit 1
fi

MFA_HASH="$(L2_MFA_PIN_VAL="$MFA_PIN" python3 -c 'import hashlib, os; salt = "rspm-noc-l2-salt-v1"; d = hashlib.pbkdf2_hmac("sha256", os.environ["L2_MFA_PIN_VAL"].encode("utf-8"), salt.encode("utf-8"), 100_000); print(f"{salt}${d.hex()}")')"
HMAC_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"

gcloud config set project "$PROJECT_ID" >/dev/null

echo "Enabling required GCP APIs in $PROJECT_ID..."
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  cloudbuild.googleapis.com

echo "Ensuring Artifact Registry repository '$REPO_NAME' in $REGION..."
if ! gcloud artifacts repositories describe "$REPO_NAME" --location="$REGION" >/dev/null 2>&1; then
  gcloud artifacts repositories create "$REPO_NAME" \
    --repository-format=docker \
    --location="$REGION" \
    --description="RSPM Voice NOC Workbench container images"
fi

upsert_secret() {
  local name="$1"
  local value="$2"
  if ! gcloud secrets describe "$name" >/dev/null 2>&1; then
    gcloud secrets create "$name" --replication-policy="user-managed" --locations="$REGION" >/dev/null
  fi
  printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
}

echo "Storing secrets securely in Secret Manager ($REGION)..."
upsert_secret "gemini-api-key" "$GEMINI_KEY"
upsert_secret "hitl-mfa-pin-hash" "$MFA_HASH"
upsert_secret "audit-hmac-secret" "$HMAC_SECRET"

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
CLOUD_RUN_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
for sec in gemini-api-key hitl-mfa-pin-hash audit-hmac-secret; do
  gcloud secrets add-iam-policy-binding "$sec" \
    --member="serviceAccount:${CLOUD_RUN_SA}" \
    --role="roles/secretmanager.secretAccessor" >/dev/null 2>&1 || true
done

echo "Ensuring Cloud Build & Artifact Registry IAM permissions on ${CLOUD_RUN_SA}..."
for role in \
  roles/cloudbuild.builds.builder \
  roles/storage.objectAdmin \
  roles/artifactregistry.writer \
  roles/logging.logWriter; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:${CLOUD_RUN_SA}" \
    --role="$role" \
    --condition=None >/dev/null
done

IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/workbench:latest"
echo "Building container remotely via Cloud Build: $IMAGE_URI"
if ! gcloud builds submit --tag "$IMAGE_URI" .; then
  echo "Waiting 15s for newly added GCP IAM bindings to propagate and retrying Cloud Build..."
  sleep 15
  gcloud builds submit --tag "$IMAGE_URI" .
fi

echo "Deploying Cloud Run service '$SERVICE_NAME' in $REGION..."
gcloud run deploy "$SERVICE_NAME" \
  --image="$IMAGE_URI" \
  --region="$REGION" \
  --platform=managed \
  --memory=512Mi \
  --cpu=1 \
  --min-instances=0 \
  --max-instances=1 \
  --concurrency=40 \
  --timeout=3600 \
  --session-affinity \
  --set-env-vars="RSPM_MODE=simulator,GCP_REGION=${REGION},RATE_LIMIT_READ_PER_MIN=120,RATE_LIMIT_WRITE_PER_MIN=30" \
  --set-secrets="GEMINI_API_KEY=gemini-api-key:latest,HITL_MFA_PIN_HASH=hitl-mfa-pin-hash:latest,AUDIT_HMAC_SECRET=audit-hmac-secret:latest" \
  --allow-unauthenticated

SERVICE_URL="$(gcloud run services describe "$SERVICE_NAME" --region="$REGION" --format='value(status.url)')"
gcloud run services update "$SERVICE_NAME" \
  --region="$REGION" \
  --update-env-vars="ALLOWED_ORIGINS=${SERVICE_URL}" >/dev/null

echo ""
echo "Deployment complete!"
echo "Live Workbench URL: ${SERVICE_URL}"
echo "Health check:       ${SERVICE_URL}/health"
