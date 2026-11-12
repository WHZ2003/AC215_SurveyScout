#!/bin/bash
# Logical PostgreSQL backup + versioned file data. Chroma is separately captured by disk snapshots.
set -euo pipefail
umask 077
cd /srv/surveyscout/app
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup=/srv/surveyscout/backups/$stamp
mkdir -p "$backup"
compose=(docker compose -f docker-compose.yml -f src/deployment/compose.vm.yml)
"${compose[@]}" exec -T postgres pg_dump -U surveyscout -d surveyscout -Fc > "$backup/postgres.dump"
test -s "$backup/postgres.dump"
tar -czf "$backup/data.tgz" data
sha256sum "$backup/postgres.dump" "$backup/data.tgz" > "$backup/SHA256SUMS"
gcloud storage cp "$backup/postgres.dump" "$backup/data.tgz" "$backup/SHA256SUMS" \
    "gs://jovial-root-508703-n0-surveyscout-data/backups/$stamp/"
echo "Backup uploaded: $stamp"
