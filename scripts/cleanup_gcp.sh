#!/usr/bin/env bash
# Cleanup RSPM Telecom NOC Workbench GCP resources before promo credit expires.
set -euo pipefail

PROJECT_ID="${1:-gemini-voice-smdp-copilot}"
REGION="${2:-asia-south1}"
SERVICE_NAME="rspm-voice-noc"
REPO_NAME="rspm-noc"

if ! command -v gcloud >/dev/null 2>&1; then
  echo "ERROR: gcloud CLI not found. Run this in Google Cloud Shell: https://shell.cloud.google.com"
  exit 1
fi

gcloud config set project "$PROJECT_ID" >/dev/null

echo "This will delete Cloud Run service '$SERVICE_NAME', Artifact Registry '$REPO_NAME' ($REGION), and Secret Manager secrets in project '$PROJECT_ID'."
read -rp "Continue? (yes/no): " CONFIRM
if [[ "$CONFIRM" != "yes" ]]; then
  echo "Aborted."
  exit 0
fi

echo "Deleting Cloud Run service '$SERVICE_NAME'..."
gcloud run services delete "$SERVICE_NAME" --region="$REGION" --quiet || true

echo "Deleting Artifact Registry repository '$REPO_NAME'..."
gcloud artifacts repositories delete "$REPO_NAME" --location="$REGION" --quiet || true

for sec in gemini-api-key hitl-mfa-pin-hash audit-hmac-secret; do
  echo "Deleting secret '$sec'..."
  gcloud secrets delete "$sec" --quiet || true
done

echo ""
echo "Cleanup complete! Double-check GCP Console -> Billing -> Account management if you also want to unlink billing."
