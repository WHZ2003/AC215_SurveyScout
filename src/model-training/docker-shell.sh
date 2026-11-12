#!/bin/bash
# Development container for model-training (the course's docker-shell.sh pattern): the dev image
# of the Dockerfile, a shell, the code mounted for live edits and data/ for the datasets.
# The environment lives in /opt/venv, outside the mounts (L04). Inside, for example:
#   python -m trainer.cli label        or        pytest
# The container talks to Vertex AI and Cloud Storage with the service account key in ../secrets/
# and to Weights & Biases with WANDB_API_KEY from your shell; neither is copied into the image.
set -e
cd "$(dirname "$0")"

export IMAGE_NAME="surveyscout-model-training-dev"
export SECRETS_DIR=$(cd ../.. && pwd)/../secrets

# The build context is src/, one level up, so the image can include src/common
docker build --target dev -t "$IMAGE_NAME" -f Dockerfile ..

docker run --rm --name "$IMAGE_NAME" -ti \
  -v "$(pwd)":/app/model-training \
  -v "$(pwd)/../common":/app/common \
  -v "$(pwd)/../../data":/data \
  -v "$SECRETS_DIR":/secrets:ro \
  -e DATA_DIR=/data \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/surveyscout-service-account.json \
  -e GOOGLE_CLOUD_PROJECT="${GOOGLE_CLOUD_PROJECT:-}" \
  -e GOOGLE_CLOUD_LOCATION="${GOOGLE_CLOUD_LOCATION:-us}" \
  -e GCS_BUCKET="${GCS_BUCKET:-}" \
  -e WANDB_API_KEY="${WANDB_API_KEY:-}" \
  -e WANDB_PROJECT="${WANDB_PROJECT:-surveyscout}" \
  -e WANDB_ENTITY="${WANDB_ENTITY:-}" \
  "$IMAGE_NAME" /bin/bash
