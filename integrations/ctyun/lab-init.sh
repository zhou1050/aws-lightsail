#!/bin/bash
set -eu
cd "$(dirname "$0")"
umask 077
set -C
mkdir -p certs
if [[ -e .env || -e certs/server.key || -e certs/server.crt ]]; then
  echo "Existing configuration found, refusing to overwrite." >&2
  exit 1
fi
openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj /CN=localhost \
  -addext subjectAltName=DNS:localhost -keyout certs/server.key -out certs/server.crt
cat > .env <<EOF
NK_ORIGIN=https://localhost:18444
MASTER_KEY=$(openssl rand -base64 32)
INIT_ACCOUNT=lab_admin
INIT_PASSWORD=Aa1$(openssl rand -hex 12)
POSTGRES_PASSWORD=$(openssl rand -hex 24)
LAB_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
LAB_SECRET_KEY=$(openssl rand -hex 32)
LAB_ADMIN_PASSWORD=Aa1$(openssl rand -hex 12)
EOF
