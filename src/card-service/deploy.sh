#!/bin/bash
# Build the card API image, push it to Artifact Registry and deploy it to Cloud Run.
#
# Run from anywhere, after `gcloud auth login` and `gcloud auth configure-docker
# us-central1-docker.pkg.dev`. One-time prerequisites, listed in the README: the Cloud Run API,
# the Artifact Registry repository `surveyscout`, and the runtime service account
# `surveyscout-cards` with the role Vertex AI User.
#
# The deploy makes the service private: Cloud Run answers only callers with the role Cloud Run
# Invoker, and --no-allow-unauthenticated removes a public (allUsers) binding. Public access is
# a separate command, in the README under "Public access".
set -euo pipefail

PROJECT="${GCP_PROJECT:-surveyscout-ac215}"
REGION="${GCP_REGION:-us-central1}"
SERVICE="${SERVICE:-surveyscout-cards}"
TAG="${TAG:-$(date -u +%Y%m%d-%H%M%S)}"
# The model that answers: the endpoint of the tuned model that the pipeline run registered
CARD_MODEL="${CARD_MODEL:-projects/699068972939/locations/us/endpoints/2239731574058778624}"
MODEL_VERSION="${MODEL_VERSION:-gemini-3.5-flash-lite-cards-e3-r8}"

SRC="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/surveyscout/card-service"

# Cloud Run runs linux/amd64; a Mac builds arm64 unless told otherwise
docker buildx build --platform linux/amd64 --target run \
    -f "$SRC/card-service/Dockerfile" -t "$IMAGE:$TAG" --push "$SRC"

# Deploy the digest, not the tag: a revision then names exactly one image
DIGEST="$(gcloud artifacts docker images describe "$IMAGE:$TAG" --project "$PROJECT" \
    --format 'value(image_summary.digest)')"

gcloud run deploy "$SERVICE" --project "$PROJECT" --region "$REGION" --platform managed \
    --image "$IMAGE@$DIGEST" \
    --service-account "surveyscout-cards@$PROJECT.iam.gserviceaccount.com" \
    --no-allow-unauthenticated \
    --cpu 1 --memory 512Mi --concurrency 8 --timeout 120 --port 8080 \
    --min-instances 0 --max-instances 1 \
    --set-env-vars "GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=us,CARD_MODEL=$CARD_MODEL,MODEL_VERSION=$MODEL_VERSION" \
    --quiet

gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" \
    --format 'value(status.url)'
