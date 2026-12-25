#!/bin/bash
# Saves the database, and to S3 when a bucket is configured. A timer runs it every night.
set -euo pipefail
export PATH="$PATH:/snap/bin"
[ ! -f /etc/rapidaid.conf ] || { set -a; . /etc/rapidaid.conf; set +a; }
file="${BACKUP_DIR:-/var/tmp}/rapidaid-$(date -u +%Y-%m-%dT%H%M%SZ).dump"
project="${COMPOSE_PROJECT_NAME:-rapidaid-live}"
db="$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter label=com.docker.compose.service=db)"
[ -n "$db" ] || { echo "the database is not running" >&2; exit 1; }

docker exec "$db" pg_dump -U rapidaid --format=custom rapidaid > "$file"
# A file that cannot be read is not a backup.
contents="$(docker exec -i "$db" pg_restore --list < "$file")"
[[ "$contents" == *"TABLE DATA public incidents"* ]] || { echo "the backup is incomplete" >&2; exit 1; }
if [ -n "${BACKUP_BUCKET:-}" ]; then
  aws s3 cp --only-show-errors "$file" "s3://$BACKUP_BUCKET/"
  rm "$file"
fi
echo "saved $(basename "$file")"
