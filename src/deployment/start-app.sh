#!/bin/bash
set -euo pipefail
cd /srv/surveyscout/app
umask 077
gcloud secrets versions access latest --secret=surveyscout-vm-runtime --project=jovial-root-508703-n0 > .env.next
test -s .env.next
mv .env.next .env
chmod 600 .env
compose_args=(-f docker-compose.yml -f src/deployment/compose.vm.yml)
if [[ -f /srv/surveyscout/cloudrun-data.env ]]; then
  # Installed only when this VM supplies private data services to Cloud Run.
  source /srv/surveyscout/cloudrun-data.env
  export VM_PRIVATE_IP
  compose_args+=(-f src/deployment/compose.cloudrun-data.yml)
fi
docker compose "${compose_args[@]}" up -d --no-build
