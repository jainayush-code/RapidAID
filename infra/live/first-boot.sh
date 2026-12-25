#!/bin/bash
# Runs once, when the server is created. Its log is /var/log/cloud-init-output.log
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y docker.io docker-compose-v2 docker-buildx git unattended-upgrades
snap install aws-cli --classic

# Building the web app needs more memory than running it.
fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo "/swapfile none swap sw 0 0" >> /etc/fstab

cat > /etc/rapidaid.conf <<CONF
SITE=${site}
BACKUP_BUCKET=${bucket}
AWS_DEFAULT_REGION=${region}
CONF

git clone --depth 1 "${repository}" /opt/rapidaid
cp /opt/rapidaid/infra/live/rapidaid-backup.* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now rapidaid-backup.timer
/opt/rapidaid/infra/live/deploy.sh
