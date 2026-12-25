#!/bin/bash
# Puts the newest version of main live. Run it on the server: sudo /opt/rapidaid/infra/live/deploy.sh
set -euo pipefail
set -a; . /etc/rapidaid.conf; set +a
cd /opt/rapidaid
if [ "${1:-}" != "--no-update" ]; then
  git fetch --depth 1 origin main && git reset --hard origin/main
  exec "$0" --no-update  # this file may have changed too
fi
export PATH="$PATH:/snap/bin"

# Secrets are created here on the first start and kept in Parameter Store, encrypted. They are
# never in Git or in Terraform's state, and they survive if the server is replaced.
secret() {
  local name="/rapidaid/$1"
  if ! aws ssm get-parameter --with-decryption --name "$name" --query Parameter.Value --output text 2>/dev/null; then
    aws ssm put-parameter --type SecureString --name "$name" --value "$(openssl rand -hex 32)" >/dev/null
    aws ssm get-parameter --with-decryption --name "$name" --query Parameter.Value --output text
  fi
}
umask 077
{
  echo "SITE=$SITE"
  for name in POSTGRES_PASSWORD JWT_SECRET DATA_KEY ADMIN_PASSWORD; do
    value="$(secret "$name")"
    [ "${#value}" -ge 32 ] || { echo "no value for $name" >&2; exit 1; }
    echo "$name=$value"
  done
  echo "DEMO_PASSWORD=welcome-to-rapidaid"  # shown to every visitor on purpose
} > /run/rapidaid.env

live() { docker compose --env-file /run/rapidaid.env -f docker-compose.yml -f infra/live/compose.yml --profile demo --profile sos "$@"; }
# One after the other: a small server has the memory for one build at a time.
live build api
live build web
live up -d --no-build --wait --wait-timeout 600 --remove-orphans
docker image prune -f >/dev/null
echo "Live at https://$SITE"
