#!/bin/bash
# Development container for the data-collector (the course's docker-shell.sh pattern): the dev
# image of the Dockerfile, a shell, the code mounted for live edits and data/ for the snapshots.
# The environment lives in /opt/venv, outside the mounts (L04). Inside, for example:
#   python -m collector.cli all        or        pytest
# `docker compose up` runs the slim run image instead.
set -e
cd "$(dirname "$0")"

export IMAGE_NAME="surveyscout-data-collector-dev"

# The build context is src/, one level up, so the image can include src/common
docker build --target dev -t "$IMAGE_NAME" -f Dockerfile ..

docker run --rm --name "$IMAGE_NAME" -ti \
  -v "$(pwd)":/app/data-collector \
  -v "$(pwd)/../common":/app/common \
  -v "$(pwd)/../../data":/data \
  -e DATA_DIR=/data \
  -e S2_API_KEY="${S2_API_KEY:-}" \
  "$IMAGE_NAME" /bin/bash
