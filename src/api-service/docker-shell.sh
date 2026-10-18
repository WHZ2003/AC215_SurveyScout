#!/bin/bash
# Development container for the api-service (the course's docker-shell.sh pattern): the dev image
# of the Dockerfile running uvicorn with live reload, the code mounted from this folder.
# It joins the compose network to reach mcp-service and postgres, and takes port 9000, so stop
# the compose copy first:   docker compose up -d mcp-service && docker compose stop api-service
set -e
cd "$(dirname "$0")"

export IMAGE_NAME="surveyscout-api-service-dev"

docker build --target dev -t "$IMAGE_NAME" -f Dockerfile .

# Keys come from your shell, never from a file in the image (L10)
docker run --rm --name "$IMAGE_NAME" -ti \
  --network surveyscout_default \
  -p 127.0.0.1:9000:9000 \
  -v "$(pwd)":/app \
  -e MCP_URL=http://mcp-service:8080/mcp \
  -e MEMORY_DATABASE_URL="postgresql+psycopg://surveyscout:${POSTGRES_PASSWORD:-surveyscout}@postgres:5432/surveyscout" \
  -e DEEPSEEK_API_KEY="${DEEPSEEK_API_KEY:-}" \
  -e OPENAI_API_KEY="${OPENAI_API_KEY:-}" \
  -e TYPESAFE_API_KEY="${TYPESAFE_API_KEY:-}" \
  "$IMAGE_NAME" \
  uvicorn api.service:app --host 0.0.0.0 --port 9000 --reload
