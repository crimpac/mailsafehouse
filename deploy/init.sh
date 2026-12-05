#!/bin/sh
# Create the .env file and secrets for a new Mail Safehouse install.
# Safe to re-run: existing files are never overwritten.
#
# Usage: ./init.sh [hostname] [https-port]
set -eu

cd "$(dirname "$0")"
HOSTNAME_ARG="${1:-$(hostname -f 2>/dev/null || hostname)}"
PORT_ARG="${2:-443}"
if [ "$PORT_ARG" = 443 ]; then
    BASE_URL="https://${HOSTNAME_ARG}"
else
    BASE_URL="https://${HOSTNAME_ARG}:${PORT_ARG}"
fi

umask 077
mkdir -p secrets
chmod 0700 secrets

if [ ! -f secrets/master_key ]; then
    # 32 random bytes, URL-safe base64 (what s365b expects).
    head -c 32 /dev/urandom | base64 | tr '+/' '-_' > secrets/master_key
    echo "created secrets/master_key  -- back this file up; without it stored credentials cannot be decrypted"
fi
# Compose bind-mounts secret files with their host permissions. The app runs as
# UID 10001, so the file must be readable inside the container; the 0700
# secrets/ directory keeps other host users out.
chmod 0644 secrets/master_key

if [ ! -f .env ]; then
    PG_PASS="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
    cat > .env <<EOF
# Mail Safehouse settings. Guide: https://crimpac.github.io/mailsafehouse/
# Names the containers and volumes (mailsafehouse-api-1, mailsafehouse_pgdata, ...).
COMPOSE_PROJECT_NAME=mailsafehouse
POSTGRES_PASSWORD=${PG_PASS}
S365B_HOSTNAME=${HOSTNAME_ARG}
S365B_HTTPS_PORT=${PORT_ARG}
S365B_BASE_URL=${BASE_URL}
S365B_TIMEZONE=UTC
S365B_LOG_LEVEL=INFO
# Allow-list of modules (empty = all installed):
S365B_MODULES=
EOF
    chmod 0600 .env
    echo "created .env for ${BASE_URL}"
fi
echo "ready: docker compose up -d --build"
