#!/usr/bin/env bash
# Boot entrypoint: set PUBLIC_ADDRESS (unless pinned via HALLSPEAK_STATIC_CONFIG=1) and start Compose.
set -euo pipefail

APP_DIR="${HALLSPEAK_APP_DIR:-/opt/hallspeak}"
ENV_FILE="${APP_DIR}/.env"
DETECT="${APP_DIR}/scripts/detect-public-address.sh"

cd "${APP_DIR}"

STATIC_CONFIG="$(awk -F= '/^HALLSPEAK_STATIC_CONFIG=/{print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"

if [[ "${STATIC_CONFIG}" != "1" ]]; then
  # Dynamic DHCP mode (before harden.sh pins static config): wait up to ~2 minutes for IPv4 and rewrite Caddyfile.
  for _ in $(seq 1 60); do
    if HALLSPEAK_ENV_FILE="${ENV_FILE}" "${DETECT}"; then
      break
    fi
    sleep 2
  done

  if ! grep -qE '^PUBLIC_ADDRESS=[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' "${ENV_FILE}"; then
    echo "start-hallspeak: PUBLIC_ADDRESS still unset; refusing to start" >&2
    exit 1
  fi

  IP="$(awk -F= '/^PUBLIC_ADDRESS=/{print $2; exit}' "${ENV_FILE}")"
  cat >"${APP_DIR}/Caddyfile" <<EOF
{
	auto_https disable_redirects
	local_certs
}

https://hallspeak.local, https://hallspeak.lan, https://localhost, https://${IP} {
	tls internal
	reverse_proxy 127.0.0.1:3000
}

http://hallspeak.local, http://hallspeak.lan, http://localhost, http://${IP} {
	reverse_proxy 127.0.0.1:3000
}
EOF
else
  # Fixed field-kit mode: keep /opt/hallspeak/.env and /opt/hallspeak/Caddyfile untouched.
  if ! grep -qE '^PUBLIC_ADDRESS=.+$' "${ENV_FILE}"; then
    echo "start-hallspeak: HALLSPEAK_STATIC_CONFIG=1 set, but PUBLIC_ADDRESS is empty in ${ENV_FILE}" >&2
    exit 1
  fi
fi

exec docker compose -f "${APP_DIR}/compose.yaml" --env-file "${ENV_FILE}" up -d --remove-orphans
