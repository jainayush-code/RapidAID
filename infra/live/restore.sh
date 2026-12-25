#!/bin/bash
# Replaces the whole database with a backup:  sudo infra/live/restore.sh file.dump
# Fetch one first with:  aws s3 cp s3://BUCKET/NAME.dump .
set -euo pipefail
file="${1:?which backup file?}"
project="${COMPOSE_PROJECT_NAME:-rapidaid-live}"
find_service() { docker ps -aq --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=$1"; }
db="$(find_service db)"
programs=()
for name in api sos dispatcher relay notifications analytics tracking demo; do
  id="$(find_service "$name")"
  [ -z "$id" ] || programs+=("$id")
done

read -r -p "This erases the current database of $project. Type yes: " answer
[ "$answer" = yes ] || exit 1
docker stop -t 5 "${programs[@]}" >/dev/null
docker exec "$db" dropdb -U rapidaid --force rapidaid
docker exec "$db" createdb -U rapidaid -T template0 rapidaid
docker exec -i "$db" pg_restore -U rapidaid --exit-on-error --dbname rapidaid < "$file"
docker start "${programs[@]}" >/dev/null
echo "restored $(docker exec "$db" psql -U rapidaid -Atc 'SELECT count(*) FROM incidents') incidents"
