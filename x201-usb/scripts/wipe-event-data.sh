#!/usr/bin/env bash
# Wipe Hallspeak state (SQLite DB + admin credentials) while keeping Docker images cached.
set -euo pipefail

APP_DIR="${HALLSPEAK_APP_DIR:-/opt/hallspeak}"
DATA_DIR="${APP_DIR}/data"
IP="$(awk -F= '/^PUBLIC_ADDRESS=/{print $2; exit}' "${APP_DIR}/.env" 2>/dev/null || echo "10.10.10.10")"

echo "Stopping Hallspeak..."
docker compose -f "${APP_DIR}/compose.yaml" --env-file "${APP_DIR}/.env" down || true

echo "Removing ${DATA_DIR}..."
rm -rf "${DATA_DIR}"
mkdir -p "${DATA_DIR}"

echo "Starting Hallspeak (setup wizard open again)..."
systemctl start hallspeak.service

echo "Done. Open https://${IP}/ to create the admin account."
