#!/usr/bin/env bash
# Boot entrypoint: set PUBLIC_ADDRESS (unless pinned via HALLSPEAK_STATIC_CONFIG=1) and start Compose.
set -euo pipefail

APP_DIR="${HALLSPEAK_APP_DIR:-/opt/hallspeak}"
ENV_FILE="${APP_DIR}/.env"
DETECT="${APP_DIR}/scripts/detect-public-address.sh"
export COMPOSE_PROJECT_NAME=hallspeak

mkdir -p "${APP_DIR}/data"
cd "${APP_DIR}"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "start-hallspeak: missing ${ENV_FILE}; re-run install.sh or harden.sh" >&2
  exit 1
fi

STATIC_CONFIG="$(awk -F= '/^HALLSPEAK_STATIC_CONFIG=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
CADDY_CHANGED=0

if [[ "${STATIC_CONFIG}" != "1" ]]; then
  # Dynamic DHCP mode (before harden.sh pins static config): wait up to ~2 minutes for IPv4 and sync Caddyfile.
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

  IP="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}")"
  tmp_caddy="$(mktemp)"
  cat >"${tmp_caddy}" <<EOF
{
	auto_https disable_redirects
	local_certs
}

https://127.0.0.1, https://${IP} {
	tls internal
	reverse_proxy 127.0.0.1:3000
}

http://127.0.0.1, http://${IP} {
	reverse_proxy 127.0.0.1:3000
}
EOF
  if [[ ! -f "${APP_DIR}/Caddyfile" ]] || ! cmp -s "${tmp_caddy}" "${APP_DIR}/Caddyfile"; then
    cat "${tmp_caddy}" >"${APP_DIR}/Caddyfile"
    CADDY_CHANGED=1
  fi
  rm -f "${tmp_caddy}"
else
  # Fixed field-kit mode: keep /opt/hallspeak/.env and /opt/hallspeak/Caddyfile untouched.
  if ! grep -qE '^PUBLIC_ADDRESS=.+$' "${ENV_FILE}"; then
    echo "start-hallspeak: HALLSPEAK_STATIC_CONFIG=1 set, but PUBLIC_ADDRESS is empty in ${ENV_FILE}" >&2
    exit 1
  fi
fi

# Heal conflicting container names if someone previously started Compose from another directory.
for cname in hallspeak hallspeak-caddy; do
  proj="$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "${cname}" 2>/dev/null || true)"
  if [[ -n "${proj}" && "${proj}" != "${COMPOSE_PROJECT_NAME}" ]]; then
    echo "start-hallspeak: removing conflicting container ${cname} from project '${proj}'"
    docker rm -f "${cname}" >/dev/null 2>&1 || true
  fi
done

EXTRA_FLAGS=()
if (( CADDY_CHANGED == 1 )); then
  EXTRA_FLAGS+=(--force-recreate)
fi

exec docker compose -f "${APP_DIR}/compose.yaml" --env-file "${ENV_FILE}" up -d "${EXTRA_FLAGS[@]}" --remove-orphans
