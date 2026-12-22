#!/usr/bin/env bash
# Desktop helper: open the Hallspeak admin UI (/admin) in Firefox.
# Pass --wait (used by login autostart) to poll briefly while Docker starts on boot.
set -euo pipefail

ENV_FILE="${HALLSPEAK_ENV_FILE:-/opt/hallspeak/.env}"
PINNED_IP="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
BROWSER="${HALLSPEAK_BROWSER:-firefox}"

if [[ "${1:-}" == "--wait" ]]; then
  for _ in $(seq 1 15); do
    if curl -skf --max-time 1 "https://127.0.0.1/api/version" >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
fi

if [[ -n "${HALLSPEAK_ADMIN_URL:-}" ]]; then
  URL="${HALLSPEAK_ADMIN_URL}"
elif [[ -n "${PINNED_IP}" ]] && ip -4 -o addr show 2>/dev/null | grep -Fq " ${PINNED_IP}/"; then
  URL="https://${PINNED_IP}/admin"
else
  URL="https://127.0.0.1/admin"
fi

exec "${BROWSER}" --new-window "${URL}"
