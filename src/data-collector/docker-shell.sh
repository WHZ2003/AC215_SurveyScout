#!/bin/bash
# Build the data-collector image and open a shell in it, with the code and the data mounted,
# for development (the course's docker-shell.sh pattern). `docker compose up` runs it for real.
set -e

export IMAGE_NAME="surveyscout-data-collector"
export BASE_DIR=$(pwd)
export DATA_DIR=$(pwd)/../../data

# The build context is src/, one level up, so the image can include src/common
docker build -t "$IMAGE_NAME" -f Dockerfile ..

docker run --rm --name "$IMAGE_NAME" -ti \
  --entrypoint /bin/bash \
  -v "$BASE_DIR":/app/data-collector \
  -v "$DATA_DIR":/data \
  -e DATA_DIR=/data \
  -e S2_API_KEY="${S2_API_KEY:-}" \
  "$IMAGE_NAME"
