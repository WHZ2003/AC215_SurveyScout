#!/bin/bash
# Open a shell with DVC, the repository mounted at /repo and the service account key at /secrets
# (the course's data-versioning tutorial pattern). Then: dvc add, git commit, git tag, dvc push.
set -e
cd "$(dirname "$0")"

export IMAGE_NAME="surveyscout-data-versioning"
export REPO_DIR=$(cd ../.. && pwd)
export SECRETS_DIR=$(cd ../.. && pwd)/../secrets
export GOOGLE_APPLICATION_CREDENTIALS=/secrets/surveyscout-service-account.json

docker build -t "$IMAGE_NAME" -f Dockerfile .

docker run --rm --name "$IMAGE_NAME" -ti \
  -v "$REPO_DIR":/repo \
  -v "$SECRETS_DIR":/secrets:ro \
  -v "$HOME/.gitconfig":/home/app/.gitconfig:ro \
  -e GOOGLE_APPLICATION_CREDENTIALS="$GOOGLE_APPLICATION_CREDENTIALS" \
  "$IMAGE_NAME"
