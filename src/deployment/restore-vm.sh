#!/bin/bash
# Run as root once on the NEW VM, never on an existing application database.
set -euo pipefail
cd /srv/surveyscout/app
test ! -e /srv/surveyscout/migration-restored
backup=/srv/surveyscout/backups
gcloud storage cp gs://jovial-root-508703-n0-surveyscout-data/migration/20261112/postgres.dump \
    gs://jovial-root-508703-n0-surveyscout-data/migration/20261112/chroma-data.tgz \
    gs://jovial-root-508703-n0-surveyscout-data/migration/20261112/model-cache.tgz \
    gs://jovial-root-508703-n0-surveyscout-data/migration/20261112/local-postgres-counts.txt \
    gs://jovial-root-508703-n0-surveyscout-data/migration/20261112/migration-checksums.json "$backup/"
python3 - <<'PY'
import hashlib, json
from pathlib import Path
backup = Path('/srv/surveyscout/backups')
for record in json.loads((backup/'migration-checksums.json').read_text(encoding='utf-8-sig')):
    path = backup / record['name']
    if hashlib.sha256(path.read_bytes()).hexdigest().upper() != record['sha256']:
        raise SystemExit(f'Archive checksum mismatch: {path.name}')
manifest = json.loads((backup/'source-data-sha256.json').read_text())
checked = 0
for name, digest in manifest.items():
    if name.startswith('data/'):
        path = Path('/srv/surveyscout/app') / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise SystemExit(f'Data checksum mismatch: {name}')
        checked += 1
print(f'Archive checksums and {checked} data-file checksums passed')
PY
compose=(docker compose -f docker-compose.yml -f src/deployment/compose.vm.yml)
tables=$("${compose[@]}" exec -T postgres psql -U surveyscout -d surveyscout -Atc "SELECT count(*) FROM pg_tables WHERE schemaname='public'")
test "$tables" = 0 || { echo 'Refusing to restore into a nonempty database'; exit 1; }
"${compose[@]}" exec -T postgres pg_restore -U surveyscout -d surveyscout --no-owner --no-acl --exit-on-error < "$backup/postgres.dump"
for item in chroma_data:chroma-data.tgz model_cache:model-cache.tgz; do
    volume=${item%%:*}
    archive=${item#*:}
    docker volume create "surveyscout_$volume"
    docker run --rm --network none -v "surveyscout_$volume:/destination" -v "$backup:/backup:ro" \
        postgres:16-alpine sh -c 'test -z "$(ls -A /destination)" && tar -xzf "/backup/$1" -C /destination' sh "$archive"
done
"${compose[@]}" exec -T postgres psql -U surveyscout -d surveyscout -At < src/deployment/count-tables.sql > "$backup/cloud-postgres-counts.txt"
python3 - <<'PY'
from pathlib import Path
backup=Path('/srv/surveyscout/backups')
local=(backup/'local-postgres-counts.txt').read_text(encoding='utf-8-sig').splitlines()
cloud=(backup/'cloud-postgres-counts.txt').read_text().splitlines()
if local != cloud:
    raise SystemExit('Database row counts differ; do not mark migration complete')
print('All PostgreSQL table row counts match the source')
PY
install -m 644 src/deployment/surveyscout.service /etc/systemd/system/
install -m 644 src/deployment/surveyscout-backup.service /etc/systemd/system/
install -m 644 src/deployment/surveyscout-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now surveyscout.service
systemctl enable --now surveyscout-backup.timer
touch /srv/surveyscout/migration-restored
"${compose[@]}" ps
