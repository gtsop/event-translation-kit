#!/usr/bin/env bash
# Toggle X201 Wi-Fi on (for debugging) or off (for event lockdown) without breaking 10.10.10.10 on Ethernet.
# Usage:
#   sudo ./enable-wifi-debug.sh          # unblock & enable Wi-Fi, keep 10.10.10.10 from hijacking default route
#   sudo ./enable-wifi-debug.sh --off    # disable & rfkill-block Wi-Fi again for events
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0 [--off]" >&2
  exit 1
fi

MODE="on"
if [[ "${1:-}" == "--off" || "${1:-}" == "--lock" ]]; then
  MODE="off"
fi

# Ensure hallspeak-lan never claims a dead default gateway/DNS that conflicts with Wi-Fi
while IFS=: read -r cuuid ctype cname; do
  if [[ "${ctype}" == "802-3-ethernet" && "${cname}" == "hallspeak-lan" ]]; then
    nmcli connection modify uuid "${cuuid}" ipv4.gateway "" ipv4.dns "" ipv4.never-default yes || true
    nmcli connection up uuid "${cuuid}" >/dev/null 2>&1 || true
  fi
done < <(nmcli -t -f UUID,TYPE,NAME connection show 2>/dev/null || true)

if [[ "${MODE}" == "off" ]]; then
  echo "==> Disabling and blocking Wi-Fi for event lockdown"
  nmcli radio wifi off 2>/dev/null || true
  rfkill block wifi 2>/dev/null || true
  rfkill list wifi || true
  exit 0
fi

echo "==> Unblocking and enabling Wi-Fi"
rfkill unblock wifi 2>/dev/null || true
rfkill unblock wlan 2>/dev/null || true
nmcli radio wifi on

echo "==> Current radio / IP state"
rfkill list wifi || true
nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device status || true
ip -4 route || true

cat <<'EOF'

Wi-Fi is enabled (and hallspeak-lan 10.10.10.10/24 will not hijack your default route or DNS).
Connect via the NetworkManager tray icon, or:
  nmcli device wifi list
  sudo nmcli device wifi connect 'SSID' password '...'

To lock Wi-Fi back down before an event:
  sudo ./enable-wifi-debug.sh --off
EOF
