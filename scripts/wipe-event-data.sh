#!/usr/bin/env bash
# Wipe Hallspeak state (SQLite DB + admin credentials) while keeping Docker images cached.
set -euo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  echo "Usage: sudo ./wipe-event-data.sh"
  echo "Wipes /opt/hallspeak/data (SQLite DB + admin credentials) while keeping Docker images cached."
  exit 0
fi

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi

APP_DIR="${HALLSPEAK_APP_DIR:-/opt/hallspeak}"
DATA_DIR="${APP_DIR}/data"
ENV_FILE="${APP_DIR}/.env"
export COMPOSE_PROJECT_NAME=hallspeak

if [[ ! -f "${APP_DIR}/compose.yaml" || ! -f "${ENV_FILE}" ]]; then
  echo "Error: ${APP_DIR} is not initialized yet. Run 'sudo ./install.sh' first." >&2
  exit 1
fi

IP="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
IP="${IP:-10.10.10.10}"
PUID="$(awk -F= '/^PUID=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
PGID="$(awk -F= '/^PGID=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
if [[ -z "${PUID}" || -z "${PGID}" ]]; then
  IFS=: read -r PUID PGID < <(stat -c '%u:%g' "${APP_DIR}" 2>/dev/null || echo "1000:1000")
fi

echo "Stopping Hallspeak..."
systemctl stop hallspeak.service 2>/dev/null || true
docker compose -f "${APP_DIR}/compose.yaml" --env-file "${ENV_FILE}" down || true

echo "Resetting ${DATA_DIR}..."
rm -rf "${DATA_DIR}"
mkdir -p "${DATA_DIR}"
chown "${PUID}:${PGID}" "${DATA_DIR}" || true

echo "Starting Hallspeak (setup wizard open again)..."
systemctl restart hallspeak.service

for _ in $(seq 1 15); do
  if curl -skf --max-time 2 "https://127.0.0.1/api/version" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

echo "Done. Open https://${IP}/admin to create the admin account."
