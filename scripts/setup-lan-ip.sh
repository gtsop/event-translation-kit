#!/usr/bin/env bash
# Add or clear a temporary IPv4 address on the laptop's Ethernet port so you can reach
# factory-default router or WAP interfaces without losing 10.10.10.10/24 or breaking Wi-Fi internet.
#
# Usage:
#   sudo ./setup-lan-ip.sh router                  # add selected router's factory subnet & ping factory IP
#   sudo ./setup-lan-ip.sh wap                     # add selected WAP's factory subnet & ping factory IP
#   sudo ./setup-lan-ip.sh 192.168.1.100/24 [IP]   # add custom CIDR (& optionally ping IP)
#   sudo ./setup-lan-ip.sh reset                   # remove extra Ethernet IPs, keep 10.10.10.10/24
#   sudo ./setup-lan-ip.sh status                  # show current Ethernet IPv4 addresses
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/hardware.sh
source "${SCRIPT_DIR}/lib/hardware.sh"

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
  sudo ./setup-lan-ip.sh router                 # selected router factory subnet
  sudo ./setup-lan-ip.sh wap                    # selected WAP factory subnet
  sudo ./setup-lan-ip.sh <IP/MASK> [TARGET_IP]  # custom subnet
  sudo ./setup-lan-ip.sh reset                  # remove temporary setup IPs
EOF
  exit 0
fi

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0 $*" >&2
  exit 1
fi

ADD_CIDR=""
TARGET_IP=""
NOTE=""

case "${CMD}" in
  router|--router)
    MODEL="$(ensure_single_category_model router "${2:-}" 0 0)"
    load_driver router "${MODEL}"
    ADD_CIDR="${ROUTER_FACTORY_SETUP_CIDR}"
    TARGET_IP="${ROUTER_FACTORY_IP}"
    NOTE="Plug Ethernet into ${DRIVER_NAME} ${ROUTER_LAN_PORT_LABEL:-LAN} (not WAN), then open http://${TARGET_IP} (or run 'sudo ./configure-router.sh')."
    ;;
  wap|--wap|ap|--ap)
    MODEL="$(ensure_single_category_model wap "${2:-}" 0 0)"
    load_driver wap "${MODEL}"
    ADD_CIDR="${WAP_FACTORY_SETUP_CIDR}"
    TARGET_IP="${WAP_FACTORY_IP}"
    NOTE="Plug Ethernet into ${DRIVER_NAME}, then open: http://${TARGET_IP}"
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
    # Allow passing a known router or wap driver ID directly
    if driver_exists router "${CMD#--}"; then
      load_driver router "${CMD#--}"
      ADD_CIDR="${ROUTER_FACTORY_SETUP_CIDR}"
      TARGET_IP="${ROUTER_FACTORY_IP}"
      NOTE="Plug Ethernet into ${DRIVER_NAME} ${ROUTER_LAN_PORT_LABEL:-LAN} (not WAN), then open http://${TARGET_IP}."
    elif driver_exists wap "${CMD#--}"; then
      load_driver wap "${CMD#--}"
      ADD_CIDR="${WAP_FACTORY_SETUP_CIDR}"
      TARGET_IP="${WAP_FACTORY_IP}"
      NOTE="Plug Ethernet into ${DRIVER_NAME}, then open: http://${TARGET_IP}"
    else
      echo "Unknown argument: ${CMD}" >&2
      echo "Use: router | wap | reset | status | <IP/MASK>" >&2
      exit 1
    fi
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
    echo "No ping reply yet from ${TARGET_IP}; check power and Ethernet port." >&2
  fi
fi

echo
echo "${NOTE}"
echo "When finished configuring the device, run: sudo $0 reset"
