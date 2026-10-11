#!/bin/bash
# Build the api-service image and run uvicorn with live reload, the code mounted from this folder
# (the course's docker-shell.sh pattern). It joins the compose network to reach mcp-service:
# start the rest first with `docker compose up -d mcp-service`.
set -e

export IMAGE_NAME="surveyscout-api-service"

docker build -t "$IMAGE_NAME" -f Dockerfile .

docker run --rm --name "$IMAGE_NAME-dev" -ti \
  --network surveyscout_default \
  -p 127.0.0.1:9000:9000 \
  -v "$(pwd)":/app \
  -e MCP_URL=http://mcp-service:8080/mcp \
  -e OPENAI_API_KEY="${OPENAI_API_KEY:-}" \
  -e TYPESAFE_API_KEY="${TYPESAFE_API_KEY:-}" \
  "$IMAGE_NAME" \
  uvicorn api.service:app --host 0.0.0.0 --port 9000 --reload
