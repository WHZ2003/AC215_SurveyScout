#!/bin/bash
# Build the data-processor image and open a shell in it, with the code and the data mounted,
# for development (the course's docker-shell.sh pattern). `docker compose up` runs it for real;
# use `docker compose up -d postgres chromadb` first so the databases are there.
set -e

export IMAGE_NAME="surveyscout-data-processor"
export BASE_DIR=$(pwd)
export DATA_DIR=$(pwd)/../../data

docker build -t "$IMAGE_NAME" -f Dockerfile ..

# Join the compose network so the databases are reachable by their service names (L04)
docker run --rm --name "$IMAGE_NAME" -ti \
  --entrypoint /bin/bash \
  --network surveyscout_default \
  -v "$BASE_DIR":/app/data-processor \
  -v "$DATA_DIR":/data \
  -e DATA_DIR=/data \
  -e DATABASE_URL="postgresql+psycopg://surveyscout:surveyscout@postgres:5432/surveyscout" \
  -e CHROMA_HOST=chromadb \
  -e EMBEDDER="${EMBEDDER:-minilm}" \
  -e OPENAI_API_KEY="${OPENAI_API_KEY:-}" \
  "$IMAGE_NAME"
