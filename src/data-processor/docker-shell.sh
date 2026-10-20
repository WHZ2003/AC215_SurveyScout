#!/bin/bash
# Development container for the data-processor (the course's docker-shell.sh pattern): the dev
# image of the Dockerfile, a shell, the code mounted for live edits and data/ for the library.
# It joins the compose network, so start the databases first: docker compose up -d postgres chromadb
# Inside, for example:   python -m processor.cli all        or        pytest
set -e
cd "$(dirname "$0")"

export IMAGE_NAME="surveyscout-data-processor-dev"

# The build context is src/, one level up, so the image can include src/common
docker build --target dev -t "$IMAGE_NAME" -f Dockerfile ..

# Join the compose network so the databases are reachable by their service names (L04)
docker run --rm --name "$IMAGE_NAME" -ti \
  --network surveyscout_default \
  -v "$(pwd)":/app/data-processor \
  -v "$(pwd)/../common":/app/common \
  -v "$(pwd)/../../data":/data \
  -v surveyscout_model_cache:/home/app/.cache \
  -e DATA_DIR=/data \
  -e DATABASE_URL="postgresql+psycopg://surveyscout:${POSTGRES_PASSWORD:-surveyscout}@postgres:5432/surveyscout" \
  -e CHROMA_HOST=chromadb \
  -e EMBEDDER="${EMBEDDER:-minilm}" \
  -e OPENAI_API_KEY="${OPENAI_API_KEY:-}" \
  "$IMAGE_NAME" /bin/bash
