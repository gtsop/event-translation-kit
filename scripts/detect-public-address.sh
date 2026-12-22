#!/usr/bin/env bash
# Write the primary LAN IPv4 into /opt/hallspeak/.env as PUBLIC_ADDRESS (used prior to harden.sh).
set -euo pipefail

ENV_FILE="${HALLSPEAK_ENV_FILE:-/opt/hallspeak/.env}"
IFACE_IP=""

# Default-route source address (works with Ethernet or Wi-Fi).
IFACE_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i <= NF; i++) if ($i == "src") { print $(i + 1); exit }}' || true)"

if [[ -z "${IFACE_IP}" ]]; then
  # Fallback: first global IPv4 that is not loopback/docker/bridge or temporary router/AP setup IP.
  IFACE_IP="$(ip -4 -o addr show scope global \
    | awk '$2 !~ /^(docker|br-|veth|virbr|cni)/ {
        split($4, a, "/")
        if (a[1] != "192.168.8.100" && a[1] != "192.168.0.100") { print a[1]; exit }
      }' || true)"
fi

if [[ -z "${IFACE_IP}" ]]; then
  echo "detect-public-address: no usable IPv4 yet" >&2
  exit 1
fi

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "detect-public-address: missing ${ENV_FILE}" >&2
  exit 1
fi

CURRENT_IP="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
if [[ "${CURRENT_IP}" == "${IFACE_IP}" ]]; then
  exit 0
fi

tmp="$(mktemp)"
awk -v ip="${IFACE_IP}" '
  BEGIN { done = 0 }
  /^PUBLIC_ADDRESS=/ { print "PUBLIC_ADDRESS=" ip; done = 1; next }
  { print }
  END { if (!done) print "PUBLIC_ADDRESS=" ip }
' "${ENV_FILE}" >"${tmp}"
cat "${tmp}" >"${ENV_FILE}"
rm -f "${tmp}"

echo "detect-public-address: PUBLIC_ADDRESS=${IFACE_IP}"
