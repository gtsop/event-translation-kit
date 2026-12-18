#!/usr/bin/env bash
# Desktop helper: wait until Hallspeak answers, then open the admin UI.
set -euo pipefail

ENV_FILE="${HALLSPEAK_ENV_FILE:-/opt/hallspeak/.env}"
PINNED_IP="$(awk -F= '/^PUBLIC_ADDRESS=/{print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"

if [[ -n "${HALLSPEAK_ADMIN_URL:-}" ]]; then
  URL="${HALLSPEAK_ADMIN_URL}"
elif [[ -n "${PINNED_IP}" ]]; then
  URL="https://${PINNED_IP}/"
else
  URL="https://127.0.0.1/"
fi

BROWSER="${HALLSPEAK_BROWSER:-firefox}"

for _ in $(seq 1 90); do
  if curl -skf --max-time 2 "${URL}" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

exec "${BROWSER}" --new-window "${URL}"
