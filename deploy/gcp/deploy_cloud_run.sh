#!/usr/bin/env bash
# Deploy JobHunter serverlessly on Google Cloud Run Jobs + Cloud Scheduler + Cloud Storage FUSE.
#
# Prerequisites:
#   - Run `jobhunter auth-google` and `jobhunter login-linkedin` locally ONCE so
#     `secrets/token.json`, `secrets/credentials.json`, and `data/browser_profile/` exist.
#   - Set GCP_PROJECT_ID and GCP_REGION below.
#
# Usage:
#   export GCP_PROJECT_ID="your-gcp-project-id"
#   export GCP_REGION="us-central1"
#   bash deploy/gcp/deploy_cloud_run.sh

set -euo pipefail

PROJECT_ID="${GCP_PROJECT_ID:?Set GCP_PROJECT_ID first}"
REGION="${GCP_REGION:-us-central1}"
REPO_NAME="${AR_REPO:-jobhunter}"
IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/jobhunter:latest"
BUCKET_NAME="${GCS_BUCKET:-${PROJECT_ID}-jobhunter-state}"
SA_NAME="jobhunter-runner"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

echo "==> Enabling required Google Cloud APIs..."
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  cloudscheduler.googleapis.com \
  storage.googleapis.com \
  secretmanager.googleapis.com \
  --project="${PROJECT_ID}"

echo "==> Ensuring Artifact Registry repo & GCS state bucket exist..."
gcloud artifacts repositories describe "${REPO_NAME}" --location="${REGION}" --project="${PROJECT_ID}" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "${REPO_NAME}" --repository-format=docker --location="${REGION}" --project="${PROJECT_ID}"

gcloud storage buckets describe "gs://${BUCKET_NAME}" --project="${PROJECT_ID}" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://${BUCKET_NAME}" --location="${REGION}" --project="${PROJECT_ID}"

echo "==> Ensuring dedicated service account exists..."
gcloud iam service-accounts describe "${SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "${SA_NAME}" --display-name="JobHunter Cloud Run Runner" --project="${PROJECT_ID}"

gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/storage.objectAdmin" >/dev/null

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/run.invoker" >/dev/null

echo "==> Building container image via Cloud Build..."
gcloud builds submit --tag "${IMAGE_URI}" --project="${PROJECT_ID}" .

echo "==> Uploading local secrets & browser profile to gs://${BUCKET_NAME} (if present)..."
[ -d "secrets" ] && gcloud storage cp -r secrets "gs://${BUCKET_NAME}/"
[ -d "data" ] && gcloud storage cp -r data "gs://${BUCKET_NAME}/"
[ -f ".env" ] && gcloud storage cp .env "gs://${BUCKET_NAME}/.env"

echo "==> Creating/Updating Cloud Run Job: jobhunter-gmail (lightweight, every 5 min)..."
gcloud run jobs deploy jobhunter-gmail \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --image="${IMAGE_URI}" \
  --service-account="${SA_EMAIL}" \
  --memory="512Mi" \
  --cpu="1" \
  --task-timeout="3m" \
  --max-retries="1" \
  --set-env-vars="HEADLESS=true,GOOGLE_CREDENTIALS_PATH=/mnt/state/secrets/credentials.json,GOOGLE_TOKEN_PATH=/mnt/state/secrets/token.json,DATABASE_URL=sqlite:////mnt/state/data/jobhunter.db,DATA_DIR=/mnt/state/data" \
  --add-volume="name=state,type=cloud-storage,bucket=${BUCKET_NAME}" \
  --add-volume-mount="volume=state,mount-path=/mnt/state" \
  --command="sh" \
  --args="-c,set -a && [ -f /mnt/state/.env ] && . /mnt/state/.env && set +a && jobhunter poll-gmail"

echo "==> Creating/Updating Cloud Run Job: jobhunter-apply (Chromium + LibreOffice, every 30 min)..."
gcloud run jobs deploy jobhunter-apply \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --image="${IMAGE_URI}" \
  --service-account="${SA_EMAIL}" \
  --memory="2Gi" \
  --cpu="2" \
  --task-timeout="20m" \
  --max-retries="0" \
  --set-env-vars="HEADLESS=true,GOOGLE_CREDENTIALS_PATH=/mnt/state/secrets/credentials.json,GOOGLE_TOKEN_PATH=/mnt/state/secrets/token.json,DATABASE_URL=sqlite:////mnt/state/data/jobhunter.db,DATA_DIR=/mnt/state/data,BROWSER_USER_DATA_DIR=/mnt/state/data/browser_profile" \
  --add-volume="name=state,type=cloud-storage,bucket=${BUCKET_NAME}" \
  --add-volume-mount="volume=state,mount-path=/mnt/state" \
  --command="sh" \
  --args="-c,set -a && [ -f /mnt/state/.env ] && . /mnt/state/.env && set +a && jobhunter apply-once"

echo "==> Wiring Cloud Scheduler triggers..."
gcloud scheduler jobs delete jobhunter-gmail-schedule --location="${REGION}" --project="${PROJECT_ID}" --quiet >/dev/null 2>&1 || true
gcloud scheduler jobs create http jobhunter-gmail-schedule \
  --project="${PROJECT_ID}" \
  --location="${REGION}" \
  --schedule="*/5 * * * *" \
  --uri="https://${REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${PROJECT_ID}/jobs/jobhunter-gmail:run" \
  --http-method="POST" \
  --oauth-service-account-email="${SA_EMAIL}"

gcloud scheduler jobs delete jobhunter-apply-schedule --location="${REGION}" --project="${PROJECT_ID}" --quiet >/dev/null 2>&1 || true
gcloud scheduler jobs create http jobhunter-apply-schedule \
  --project="${PROJECT_ID}" \
  --location="${REGION}" \
  --schedule="*/30 * * * *" \
  --uri="https://${REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${PROJECT_ID}/jobs/jobhunter-apply:run" \
  --http-method="POST" \
  --oauth-service-account-email="${SA_EMAIL}"

echo ""
echo "==> Cloud Run Jobs + Cloud Scheduler deployed successfully!"
echo "    Test manually with:"
echo "      gcloud run jobs execute jobhunter-gmail --region=${REGION} --project=${PROJECT_ID}"
echo "      gcloud run jobs execute jobhunter-apply --region=${REGION} --project=${PROJECT_ID}"
