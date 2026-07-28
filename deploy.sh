#!/usr/bin/env bash
#
# One-shot deploy: enable APIs, build from source, deploy to Cloud Run,
# turn on IAP, and grant yourself access.
#
# Usage:
#   ./deploy.sh                       # deploy, keep existing access list
#   ./deploy.sh you@example.com       # deploy and grant that user access
#
set -euo pipefail

SERVICE="${SERVICE:-private-app}"
REGION="${REGION:-us-central1}"
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
GRANT_USER="${1:-}"

if [[ -z "$PROJECT" || "$PROJECT" == "(unset)" ]]; then
  echo "No project set. Run: gcloud config set project YOUR_PROJECT_ID" >&2
  exit 1
fi

echo "==> Project: $PROJECT   Service: $SERVICE   Region: $REGION"

echo "==> Enabling required APIs (idempotent, slow the first time)"
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  iap.googleapis.com \
  secretmanager.googleapis.com \
  --project "$PROJECT"

echo "==> Deploying from source"
gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --project "$PROJECT" \
  --set-env-vars AUTH_MODE=iap \
  --memory 512Mi \
  --cpu 1 \
  --min-instances 0 \
  --max-instances 5 \
  --allow-unauthenticated \
  --iap

if [[ -n "$GRANT_USER" ]]; then
  echo "==> Granting $GRANT_USER access through IAP"
  gcloud beta run services add-iam-policy-binding "$SERVICE" \
    --region "$REGION" \
    --project "$PROJECT" \
    --member "user:$GRANT_USER" \
    --role "roles/run.invoker"

  gcloud beta run services add-iam-policy-binding "$SERVICE" \
    --region "$REGION" \
    --project "$PROJECT" \
    --member "user:$GRANT_USER" \
    --role "roles/iap.httpsResourceAccessor"
fi

URL="$(gcloud run services describe "$SERVICE" \
  --region "$REGION" --project "$PROJECT" --format='value(status.url)')"

echo
echo "==> Deployed: $URL"
echo "    IAP propagation can take a few minutes on the first deploy."
echo "    Set IAP_AUDIENCE afterwards (see README, step 5) to enable strict"
echo "    JWT audience checking."
