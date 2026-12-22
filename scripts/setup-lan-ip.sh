#!/usr/bin/env bash
# Add or clear a temporary IPv4 address on the X201's Ethernet port so you can reach
# factory-reset devices (GL-AR750 at 192.168.8.1, TL-WA1201 at 192.168.0.254) without
# losing 10.10.10.10/24 or breaking Wi-Fi internet.
#
# Usage:
#   sudo ./setup-lan-ip.sh ar750                   # add 192.168.8.100/24 & ping 192.168.8.1
#   sudo ./setup-lan-ip.sh wa1201                  # add 192.168.0.100/24 & ping 192.168.0.254
#   sudo ./setup-lan-ip.sh 192.168.1.100/24 [IP]   # add custom CIDR (& optionally ping IP)
#   sudo ./setup-lan-ip.sh reset                   # remove extra Ethernet IPs, keep 10.10.10.10/24
#   sudo ./setup-lan-ip.sh status                  # show current Ethernet IPv4 addresses
set -euo pipefail

ETH_DEV="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
if [[ -z "${ETH_DEV}" ]]; then
  ETH_DEV="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
fi

if [[ -z "${ETH_DEV}" ]]; then
  echo "Error: could not detect a wired Ethernet interface." >&2
  exit 1
fi

ENV_FILE="${HALLSPEAK_ENV_FILE:-/opt/hallspeak/.env}"
STATIC_CFG="$(awk -F= '/^HALLSPEAK_STATIC_CONFIG=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
ENV_IP=""
if [[ "${STATIC_CFG}" == "1" ]]; then
  ENV_IP="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
fi
HALLSPEAK_IP="${HALLSPEAK_IP:-${ENV_IP:-10.10.10.10}}"
CMD="${1:-status}"

if [[ "${CMD}" == "status" || "${CMD}" == "-h" || "${CMD}" == "--help" ]]; then
  echo "Interface: ${ETH_DEV}"
  ip -4 addr show dev "${ETH_DEV}"
  cat <<'EOF'

Usage:
  sudo ./setup-lan-ip.sh ar750                  # GL-AR750 factory UI  (http://192.168.8.1)
  sudo ./setup-lan-ip.sh wa1201                 # TL-WA1201 factory UI (http://192.168.0.254)
  sudo ./setup-lan-ip.sh <IP/MASK> [TARGET_IP]  # custom subnet
  sudo ./setup-lan-ip.sh reset                  # remove temporary setup IPs
EOF
  exit 0
fi

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0 $*" >&2
  exit 1
fi

case "${CMD}" in
  ar750|--ar750)
    ADD_CIDR="192.168.8.100/24"
    TARGET_IP="192.168.8.1"
    NOTE="Plug Ethernet into AR750 LAN1 (not WAN), then open http://192.168.8.1 (or run 'sudo ./configure-ar750.sh' for full headless setup)."
    ;;
  wa1201|--wa1201|ap|--ap)
    ADD_CIDR="192.168.0.100/24"
    TARGET_IP="192.168.0.254"
    NOTE="Plug Ethernet into TL-WA1201, then open: http://192.168.0.254"
    ;;
  reset|clear|--reset|--clear)
    while read -r cidr; do
      [[ -z "${cidr}" || "${cidr}" == "${HALLSPEAK_IP}/24" ]] && continue
      ip addr del "${cidr}" dev "${ETH_DEV}" 2>/dev/null || true
    done < <(ip -4 -o addr show dev "${ETH_DEV}" | awk '{print $4}')
    if nmcli -t -f NAME connection show 2>/dev/null | grep -Fxq hallspeak-lan; then
      nmcli connection up hallspeak-lan >/dev/null 2>&1 || true
    fi
    echo "Cleared temporary setup IPs on ${ETH_DEV}:"
    ip -4 addr show dev "${ETH_DEV}"
    exit 0
    ;;
  */*)
    ADD_CIDR="${CMD}"
    TARGET_IP="${2:-}"
    NOTE="Added ${ADD_CIDR} on ${ETH_DEV}."
    ;;
  *)
    echo "Unknown argument: ${CMD}" >&2
    echo "Use: ar750 | wa1201 | reset | status | <IP/MASK>" >&2
    exit 1
    ;;
esac

ip link set "${ETH_DEV}" up
ip addr replace "${ADD_CIDR}" dev "${ETH_DEV}"

echo "==> Active IPv4 addresses on ${ETH_DEV}:"
ip -4 -o addr show dev "${ETH_DEV}" | awk '{print "  " $4}'

if [[ -n "${TARGET_IP}" ]]; then
  echo "==> Pinging ${TARGET_IP} via ${ETH_DEV}..."
  if ping -I "${ETH_DEV}" -c 2 -W 1 "${TARGET_IP}"; then
    echo "Reachable: ${TARGET_IP}"
  else
    echo "No ping reply yet from ${TARGET_IP} — check power and Ethernet port." >&2
  fi
fi

echo
echo "${NOTE}"
echo "When finished configuring the device, run: sudo $0 reset"
