#!/bin/bash
set -euo pipefail
cd /srv/surveyscout/app
umask 077
gcloud secrets versions access latest --secret=surveyscout-vm-runtime --project=jovial-root-508703-n0 > .env.next
test -s .env.next
mv .env.next .env
chmod 600 .env
docker compose -f docker-compose.yml -f src/deployment/compose.vm.yml up -d --no-build
