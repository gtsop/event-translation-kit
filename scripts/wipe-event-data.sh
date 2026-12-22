#!/usr/bin/env bash
# Wipe Hallspeak state (SQLite DB + admin credentials) while keeping Docker images cached.
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi

APP_DIR="${HALLSPEAK_APP_DIR:-/opt/hallspeak}"
DATA_DIR="${APP_DIR}/data"
ENV_FILE="${APP_DIR}/.env"
export COMPOSE_PROJECT_NAME=hallspeak

IP="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
IP="${IP:-10.10.10.10}"
PUID="$(awk -F= '/^PUID=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
PGID="$(awk -F= '/^PGID=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"

echo "Stopping Hallspeak..."
systemctl stop hallspeak.service 2>/dev/null || true
docker compose -f "${APP_DIR}/compose.yaml" --env-file "${ENV_FILE}" down || true

echo "Resetting ${DATA_DIR}..."
rm -rf "${DATA_DIR}"
mkdir -p "${DATA_DIR}"
if [[ -n "${PUID}" && -n "${PGID}" ]]; then
  chown "${PUID}:${PGID}" "${DATA_DIR}" || true
fi

echo "Starting Hallspeak (setup wizard open again)..."
systemctl restart hallspeak.service

echo "Done. Open https://${IP}/admin to create the admin account."
