#!/bin/bash
# Development container for ml-workflow (the course's docker-shell.sh pattern): the dev image of
# the Dockerfile, a shell, and the code mounted for live edits. The environment lives in
# /opt/venv, outside the mount (L04). Inside, for example:
#   python -m workflow.cli compile        or        python -m workflow.cli run        or        pytest
# The container submits the pipeline with the service account key in ../secrets/; the key is
# mounted, never copied into the image. The W&B key is not needed here: the pipeline's steps
# read it from Secret Manager.
set -e
cd "$(dirname "$0")"

export IMAGE_NAME="surveyscout-ml-workflow-dev"
export SECRETS_DIR=$(cd ../.. && pwd)/../secrets

# The build context is src/, one level up, as for the other Python services
docker build --target dev -t "$IMAGE_NAME" -f Dockerfile ..

docker run --rm --name "$IMAGE_NAME" -ti \
  -v "$(pwd)":/app/ml-workflow \
  -v "$SECRETS_DIR":/secrets:ro \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/surveyscout-service-account.json \
  -e GOOGLE_CLOUD_PROJECT="${GOOGLE_CLOUD_PROJECT:-}" \
  -e GOOGLE_CLOUD_LOCATION="${GOOGLE_CLOUD_LOCATION:-us}" \
  -e GCS_BUCKET="${GCS_BUCKET:-}" \
  -e PIPELINE_REGION="${PIPELINE_REGION:-us-central1}" \
  -e PIPELINE_SERVICE_ACCOUNT="${PIPELINE_SERVICE_ACCOUNT:-}" \
  -e TRAINER_IMAGE="${TRAINER_IMAGE:-}" \
  -e WANDB_SECRET="${WANDB_SECRET:-}" \
  -e WANDB_PROJECT="${WANDB_PROJECT:-surveyscout}" \
  -e WANDB_ENTITY="${WANDB_ENTITY:-}" \
  "$IMAGE_NAME" /bin/bash
