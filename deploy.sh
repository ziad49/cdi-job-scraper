#!/bin/bash
set -euo pipefail

# Deploy Job Scraper Alternance to GCP

PROJECT_ID="${GCP_PROJECT_ID:?Set GCP_PROJECT_ID}"
REGION="europe-west1"
FUNCTION_NAME="job-scraper-alternance"
SCHEDULER_NAME="job-scraper-daily"

echo "=== Deploying $FUNCTION_NAME to $PROJECT_ID ==="

# 1. Deploy Cloud Function (Gen2)
echo "[1/3] Deploying Cloud Function..."
gcloud functions deploy "$FUNCTION_NAME" \
  --gen2 \
  --runtime=python311 \
  --region="$REGION" \
  --source=. \
  --entry-point=main \
  --trigger-http \
  --no-allow-unauthenticated \
  --memory=512MB \
  --timeout=540s \
  --set-env-vars="$(cat <<EOF
GCP_PROJECT_ID=${GCP_PROJECT_ID},\
GCP_LOCATION=${REGION},\
NOTION_API_KEY=${NOTION_API_KEY:?Set NOTION_API_KEY},\
NOTION_DATABASE_ID=${NOTION_DATABASE_ID:?Set NOTION_DATABASE_ID},\
FRANCE_TRAVAIL_CLIENT_ID=${FRANCE_TRAVAIL_CLIENT_ID:?Set FRANCE_TRAVAIL_CLIENT_ID},\
FRANCE_TRAVAIL_CLIENT_SECRET=${FRANCE_TRAVAIL_CLIENT_SECRET:?Set FRANCE_TRAVAIL_CLIENT_SECRET},\
SENDGRID_API_KEY=${SENDGRID_API_KEY:-},\
GMAIL_APP_PASSWORD=${GMAIL_APP_PASSWORD:-},\
EMAIL_TO=${EMAIL_TO:?Set EMAIL_TO},\
EMAIL_FROM=${EMAIL_FROM:-job-scraper@votredomaine.com},\
SCORE_THRESHOLD=${SCORE_THRESHOLD:-55},\
MAX_OFFERS_PER_SOURCE=${MAX_OFFERS_PER_SOURCE:-50}
EOF
)"

# 2. Get the function URL
echo "[2/3] Getting function URL..."
FUNCTION_URL=$(gcloud functions describe "$FUNCTION_NAME" \
  --gen2 \
  --region="$REGION" \
  --format="value(serviceConfig.uri)")

echo "Function URL: $FUNCTION_URL"

# 3. Create/update Cloud Scheduler job (every day at 8:00 AM Paris time)
echo "[3/3] Setting up Cloud Scheduler..."
if gcloud scheduler jobs describe "$SCHEDULER_NAME" --location="$REGION" &>/dev/null; then
  echo "Updating existing scheduler job..."
  gcloud scheduler jobs update http "$SCHEDULER_NAME" \
    --schedule="0 8,13,18 * * *" \
    --time-zone="Europe/Paris" \
    --uri="$FUNCTION_URL" \
    --http-method=POST \
    --headers="Content-Type=application/json" \
    --message-body='{}' \
    --location="$REGION"
else
  echo "Creating new scheduler job..."
  gcloud scheduler jobs create http "$SCHEDULER_NAME" \
    --schedule="0 8,13,18 * * *" \
    --time-zone="Europe/Paris" \
    --uri="$FUNCTION_URL" \
    --http-method=POST \
    --headers="Content-Type=application/json" \
    --message-body='{}' \
    --location="$REGION"
fi

echo ""
echo "=== Deployment complete ==="
echo "Function: $FUNCTION_URL"
echo "Schedule: Every day at 8:00 AM (Europe/Paris)"
echo ""
echo "Test manually:"
echo "  curl -X POST '$FUNCTION_URL' -H 'Content-Type: application/json' -d '{\"dry_run\": true}'"
