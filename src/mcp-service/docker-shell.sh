#!/bin/bash
# Development container for the mcp-service (the course's docker-shell.sh pattern): the dev image
# of the Dockerfile, a shell, the code mounted for live edits and the library read-only.
# It joins the compose network and publishes 8081, so it can run beside the compose service:
#   python -m mcp_server.server    (with MCP_PORT=8081 set below)    or    pytest
set -e
cd "$(dirname "$0")"

export IMAGE_NAME="surveyscout-mcp-service-dev"

# The build context is src/, one level up, so the image can include src/common
docker build --target dev -t "$IMAGE_NAME" -f Dockerfile ..

docker run --rm --name "$IMAGE_NAME" -ti \
  --network surveyscout_default \
  -p 127.0.0.1:8081:8081 \
  -v "$(pwd)":/app/mcp-service \
  -v "$(pwd)/../common":/app/common \
  -v "$(pwd)/../../data":/data:ro \
  -v surveyscout_model_cache:/home/app/.cache \
  -e DATA_DIR=/data \
  -e DATABASE_URL="postgresql+psycopg://surveyscout:${POSTGRES_PASSWORD:-surveyscout}@postgres:5432/surveyscout" \
  -e CHROMA_HOST=chromadb \
  -e MCP_PORT=8081 \
  "$IMAGE_NAME" /bin/bash
