#!/usr/bin/env bash
# Configure or repair the GL.iNet GL-AR750 router over SSH using OpenWrt UCI.
# Eliminates LuCI and WAN internet setup completely. Idempotent: works against both
# a factory-reset AR750 (192.168.8.1) and an already-configured one (10.10.10.1).
#
# Usage:
#   sudo ./configure-ar750.sh              # auto-detect 10.10.10.1 or 192.168.8.1
#   sudo ./configure-ar750.sh 192.168.8.1  # explicit target IP
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0 $*" >&2
  exit 1
fi

ROUTER_FINAL_IP="${ROUTER_FINAL_IP:-10.10.10.1}"
HALLSPEAK_IP="${HALLSPEAK_IP:-10.10.10.10}"
EXPLICIT_IP="${1:-}"

ETH_DEV="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
if [[ -z "${ETH_DEV}" ]]; then
  ETH_DEV="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
fi
if [[ -z "${ETH_DEV}" ]]; then
  echo "Error: could not detect a wired Ethernet interface on this machine." >&2
  exit 1
fi

ip link set "${ETH_DEV}" up
ADDED_TEMP_IP=0

cleanup_temp_ip() {
  if (( ADDED_TEMP_IP == 1 )); then
    ip addr del "192.168.8.100/24" dev "${ETH_DEV}" 2>/dev/null || true
  fi
}

TARGET_IP=""
if [[ -n "${EXPLICIT_IP}" ]]; then
  TARGET_IP="${EXPLICIT_IP}"
  if [[ "${TARGET_IP}" == 192.168.8.* ]] && ! ip -4 -o addr show dev "${ETH_DEV}" | grep -q ' 192\.168\.8\.'; then
    ip addr replace "192.168.8.100/24" dev "${ETH_DEV}"
    ADDED_TEMP_IP=1
  fi
else
  echo "==> Probing for GL-AR750 on ${ETH_DEV}..."
  if ping -I "${ETH_DEV}" -c 1 -W 1 "${ROUTER_FINAL_IP}" >/dev/null 2>&1; then
    TARGET_IP="${ROUTER_FINAL_IP}"
    echo "Found router already on kit IP: ${TARGET_IP}"
  else
    if ! ip -4 -o addr show dev "${ETH_DEV}" | grep -q ' 192\.168\.8\.'; then
      ip addr replace "192.168.8.100/24" dev "${ETH_DEV}"
      ADDED_TEMP_IP=1
    fi
    if ping -I "${ETH_DEV}" -c 2 -W 1 "192.168.8.1" >/dev/null 2>&1; then
      TARGET_IP="192.168.8.1"
      echo "Found factory-default router at: ${TARGET_IP}"
    else
      cleanup_temp_ip
      echo "Error: no response from ${ROUTER_FINAL_IP} or 192.168.8.1 on ${ETH_DEV}." >&2
      echo "Check that the AR750 is powered on, booted (~1 min), and plugged into LAN1 (not WAN)." >&2
      exit 1
    fi
  fi
fi

cat <<EOF

==> Connecting via SSH to root@${TARGET_IP}
    (If you just factory-reset the AR750 and haven't set an admin password yet,
     open http://${TARGET_IP} in Firefox first, set the password, then re-run this script.)
EOF

# Older OpenWrt/Dropbear builds on AR750 only offer ssh-rsa host keys;
# UserKnownHostsFile=/dev/null avoids host-key mismatch errors after factory resets.
SSH_OPTS=(
  -o StrictHostKeyChecking=no
  -o UserKnownHostsFile=/dev/null
  -o LogLevel=ERROR
  -o ConnectTimeout=8
  -o HostKeyAlgorithms=+ssh-rsa
  -o PubkeyAcceptedAlgorithms=+ssh-rsa
)

if ! ssh "${SSH_OPTS[@]}" "root@${TARGET_IP}" /bin/sh -s -- "${ROUTER_FINAL_IP}" <<'REMOTE_EOF'; then
set -eu

FINAL_IP="$1"

if [ ! -f /etc/openwrt_release ] || ! command -v uci >/dev/null 2>&1; then
  echo "Refusing to run: target is not an OpenWrt router." >&2
  exit 1
fi

echo "[ar750] Disabling 2.4 GHz, 5 GHz, guest, and repeater wireless interfaces..."
for dev in $(uci show wireless 2>/dev/null | sed -n 's/^wireless\.\([^.=]*\)=wifi-device$/\1/p'); do
  uci set "wireless.${dev}.disabled=1"
done
for iface in $(uci show wireless 2>/dev/null | sed -n 's/^wireless\.\([^.=]*\)=wifi-iface$/\1/p'); do
  uci set "wireless.${iface}.disabled=1"
done
uci commit wireless
wifi down >/dev/null 2>&1 || wifi reload >/dev/null 2>&1 || true

echo "[ar750] Disabling repeater, physical toggle switch, cloud, VPN, DDNS, and UPnP..."
if uci -q get repeater.@main[0] >/dev/null 2>&1; then
  uci set repeater.@main[0].disabled='1'
  uci commit repeater
fi
if uci -q get glconfig.repeater >/dev/null 2>&1; then
  uci set glconfig.repeater.autoconnect='0'
  uci commit glconfig
fi
if uci -q get glconfig.switch_button >/dev/null 2>&1; then
  uci set glconfig.switch_button.enable='0'
  uci set glconfig.switch_button.function='none'
  uci commit glconfig
fi
if uci -q get switch_button.@main[0] >/dev/null 2>&1; then
  uci set switch_button.@main[0].enabled='0'
  uci set switch_button.@main[0].func='none'
  uci commit switch_button
fi
if uci -q get glconfig.cloud >/dev/null 2>&1; then
  uci set glconfig.cloud.enable='0'
  uci commit glconfig
fi

for svc in repeater gl_cloud gl-cloud ddns miniupnpd upnpd adguardhome tor wireguard openvpn startvpn zerotier tailscale; do
  if [ -x "/etc/init.d/${svc}" ]; then
    "/etc/init.d/${svc}" stop >/dev/null 2>&1 || true
    "/etc/init.d/${svc}" disable >/dev/null 2>&1 || true
  fi
done

echo "[ar750] Configuring offline dnsmasq (no-resolv), DHCP pool (.50-.250, 2h), and disabling IPv6..."
uci set dhcp.@dnsmasq[0].noresolv='1'
uci set dhcp.@dnsmasq[0].boguspriv='1'
uci -q delete dhcp.@dnsmasq[0].address || true

uci set dhcp.lan.ignore='0'
uci set dhcp.lan.start='50'
uci set dhcp.lan.limit='201'
uci set dhcp.lan.leasetime='2h'
uci set dhcp.lan.force='1'
uci set dhcp.lan.ra='disabled'
uci set dhcp.lan.dhcpv6='disabled'
uci -q set dhcp.lan.ndp='disabled' || true
uci commit dhcp

OLD_IP="$(uci -q get network.lan.ipaddr || true)"
uci set network.lan.proto='static'
uci set "network.lan.ipaddr=${FINAL_IP}"
uci set network.lan.netmask='255.255.255.0'
uci -q delete network.lan.ip6assign || true
uci commit network

/etc/init.d/dnsmasq restart >/dev/null 2>&1 || true

if [ "${OLD_IP}" != "${FINAL_IP}" ]; then
  echo "[ar750] Switching LAN IP ${OLD_IP} -> ${FINAL_IP}..."
  ( sleep 1; /etc/init.d/network reload ) </dev/null >/dev/null 2>&1 &
else
  echo "[ar750] LAN IP already ${FINAL_IP}; reloading network..."
  /etc/init.d/network reload >/dev/null 2>&1 || true
fi
REMOTE_EOF
  echo
  echo "SSH configuration failed. If you haven't set the AR750 password yet:" >&2
  echo "  1. Open http://${TARGET_IP} in Firefox and set the admin password" >&2
  echo "  2. Re-run: sudo $0" >&2
  cleanup_temp_ip
  exit 1
fi

# Router is now on 10.10.10.1; strip any 192.168.8.x setup address from Ethernet
while read -r cidr; do
  [[ "${cidr}" == 192.168.8.* ]] && ip addr del "${cidr}" dev "${ETH_DEV}" 2>/dev/null || true
done < <(ip -4 -o addr show dev "${ETH_DEV}" | awk '{print $4}')

# Ensure X201 Ethernet still has 10.10.10.10/24 so we can verify the router at 10.10.10.1
if ! ip -4 -o addr show dev "${ETH_DEV}" | grep -Fq " ${HALLSPEAK_IP}/"; then
  ip addr replace "${HALLSPEAK_IP}/24" dev "${ETH_DEV}"
fi

echo "==> Waiting for GL-AR750 to answer at ${ROUTER_FINAL_IP}..."
reachable=0
for _ in $(seq 1 25); do
  if ping -I "${ETH_DEV}" -c 1 -W 1 "${ROUTER_FINAL_IP}" >/dev/null 2>&1; then
    reachable=1
    break
  fi
  sleep 1
done

if (( reachable == 0 )); then
  echo "Warning: router did not answer ping at ${ROUTER_FINAL_IP} within 25s (give it another 15s or power-cycle it)." >&2
  exit 1
fi

cat <<EOF

GL-AR750 configured and verified at ${ROUTER_FINAL_IP}.
- 2.4 GHz & 5 GHz Wi-Fi, Repeater, toggle switch, Cloud/VPN/UPnP: disabled
- Offline dnsmasq (no-resolv) & IPv6 disabled: enabled
- LAN IP: ${ROUTER_FINAL_IP}/24 | DHCP: 10.10.10.50-250 (2h lease)
EOF
