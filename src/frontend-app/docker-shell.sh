#!/bin/bash
# Development container for the frontend: the code is mounted, run `npm install` then `npm run dev`.
# The api-service must be reachable at http://localhost:9000 from your browser (docker compose up).
set -e
cd "$(dirname "$0")"

export IMAGE_NAME="surveyscout-frontend-dev"

docker build -t "$IMAGE_NAME" -f Dockerfile.dev .

docker run --rm --name "$IMAGE_NAME" -ti \
  -v "$(pwd)":/app \
  -p 127.0.0.1:3000:3000 \
  -e NEXT_PUBLIC_API_URL=http://localhost:9000 \
  "$IMAGE_NAME"
