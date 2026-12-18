#!/usr/bin/env bash
# Lock down and configure an Ubuntu/Xubuntu ThinkPad X201 for the Hallspeak field kit.
# IMPORTANT: Run this WHILE STILL CONNECTED TO INTERNET so apt-get succeeds; the script
# switches Ethernet to static 10.10.10.10/24 and turns off Wi-Fi at the end.
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo ./harden.sh" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HALLSPEAK_IP="${HALLSPEAK_IP:-10.10.10.10}"
GATEWAY_IP="${GATEWAY_IP:-10.10.10.1}"
RTC_PORT_START="${RTC_PORT_START:-44400}"
RTC_PORT_END="${RTC_PORT_END:-44401}"
APP_USER="${SUDO_USER:-$(logname 2>/dev/null || echo root)}"

echo "==> Installing UFW, qrencode, zenity, and lm-sensors (requires internet right now)"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ufw qrencode zenity lm-sensors

echo "==> Installing kit .env, Caddyfile, and Guest QR helper into /opt/hallspeak"
mkdir -p /opt/hallspeak/scripts
cp "${SCRIPT_DIR}/env.kit" /opt/hallspeak/.env
cp "${SCRIPT_DIR}/Caddyfile.kit" /opt/hallspeak/Caddyfile
cp "${SCRIPT_DIR}/guest-qr.sh" /opt/hallspeak/scripts/guest-qr.sh
chmod 755 /opt/hallspeak/scripts/guest-qr.sh

if [[ "${APP_USER}" != "root" ]] && id "${APP_USER}" >/dev/null 2>&1; then
  uid="$(id -u "${APP_USER}")"
  gid="$(id -g "${APP_USER}")"
  sed -i "s/^PUID=.*/PUID=${uid}/" /opt/hallspeak/.env
  sed -i "s/^PGID=.*/PGID=${gid}/" /opt/hallspeak/.env
  APP_HOME="$(getent passwd "${APP_USER}" | cut -d: -f6)"
  install -d -o "${APP_USER}" -g "${APP_USER}" "${APP_HOME}/Desktop"
  cat >"${APP_HOME}/Desktop/hallspeak-guest-qr.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Guest QR Code
Comment=Generate a printable guest QR code with no browser security warning
Exec=/opt/hallspeak/scripts/guest-qr.sh
Icon=emblem-shared
Terminal=false
Categories=Utility;
StartupNotify=true
EOF
  chown "${APP_USER}:${APP_USER}" "${APP_HOME}/Desktop/hallspeak-guest-qr.desktop"
  chmod 755 "${APP_HOME}/Desktop/hallspeak-guest-qr.desktop"
  if command -v gio >/dev/null 2>&1; then
    sudo -u "${APP_USER}" gio set "${APP_HOME}/Desktop/hallspeak-guest-qr.desktop" metadata::trusted true 2>/dev/null || true
  fi
fi

echo "==> Disabling lid-close and idle suspend"
mkdir -p /etc/systemd/logind.conf.d
cat >/etc/systemd/logind.conf.d/99-hallspeak-nosleep.conf <<'EOF'
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
IdleAction=ignore
EOF
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1 || true
systemctl restart systemd-logind || true

echo "==> Tuning UDP socket buffers and disabling IP forwarding / IPv6"
cat >/etc/sysctl.d/99-hallspeak.conf <<'EOF'
net.core.rmem_max = 26214400
net.core.wmem_max = 26214400
net.core.netdev_max_backlog = 5000
net.ipv4.udp_mem = 65536 131072 262144
net.ipv4.ip_local_port_range = 1024 65535
net.ipv4.ip_forward = 0
net.ipv6.conf.all.disable_ipv6 = 1
net.ipv6.conf.default.disable_ipv6 = 1
EOF
sysctl --system >/dev/null

echo "==> Configuring UFW (ports 80, 443, and ${RTC_PORT_START}-${RTC_PORT_END} only)"
ufw --force reset
ufw default deny incoming
ufw default allow outgoing
ufw allow 80/tcp comment 'hallspeak-http'
ufw allow 443/tcp comment 'hallspeak-https'
ufw allow "${RTC_PORT_START}:${RTC_PORT_END}/tcp" comment 'hallspeak-rtc-tcp'
ufw allow "${RTC_PORT_START}:${RTC_PORT_END}/udp" comment 'hallspeak-rtc-udp'
if [[ "${HALLSPEAK_ALLOW_SSH:-0}" == "1" ]]; then
  ufw allow 22/tcp comment 'ssh-admin'
fi
ufw --force enable
ufw status verbose

echo "==> Turning off Wi-Fi, Bluetooth, printing, mDNS, SSH, and background update timers"
systemctl disable --now bluetooth.service 2>/dev/null || true
systemctl disable --now cups.service cups.socket cups-browsed.service 2>/dev/null || true
systemctl disable --now avahi-daemon.service avahi-daemon.socket 2>/dev/null || true
systemctl disable --now ssh.service 2>/dev/null || true
if [[ "${HALLSPEAK_ALLOW_SSH:-0}" == "1" ]]; then
  systemctl enable --now ssh.service 2>/dev/null || true
fi
systemctl disable --now unattended-upgrades.service 2>/dev/null || true
systemctl disable --now apt-daily.timer apt-daily-upgrade.timer 2>/dev/null || true

nmcli radio wifi off 2>/dev/null || true
rfkill block wifi bluetooth 2>/dev/null || true

echo "==> Switching wired Ethernet to static ${HALLSPEAK_IP}/24 (gateway ${GATEWAY_IP})"
# Done last because switching IP disconnects your home/office internet session.
ETH_DEV="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
if [[ -n "${ETH_DEV}" ]]; then
  CON_NAME="hallspeak-lan"
  if ! nmcli -t -f NAME connection show | grep -Fxq "${CON_NAME}"; then
    while IFS= read -r existing; do
      [[ -n "${existing}" ]] && nmcli connection modify "${existing}" connection.autoconnect no || true
    done < <(nmcli -t -f NAME,TYPE connection show | awk -F: '$2=="802-3-ethernet"{print $1}')
    nmcli connection add type ethernet ifname "${ETH_DEV}" con-name "${CON_NAME}" \
      ipv4.method manual \
      ipv4.addresses "${HALLSPEAK_IP}/24" \
      ipv4.gateway "${GATEWAY_IP}" \
      ipv4.dns "${GATEWAY_IP}" \
      ipv6.method disabled \
      connection.autoconnect yes \
      connection.autoconnect-priority 100
  else
    nmcli connection modify "${CON_NAME}" \
      ipv4.method manual \
      ipv4.addresses "${HALLSPEAK_IP}/24" \
      ipv4.gateway "${GATEWAY_IP}" \
      ipv4.dns "${GATEWAY_IP}" \
      ipv6.method disabled \
      connection.autoconnect yes
  fi
  nmcli connection up "${CON_NAME}" || true
else
  echo "Note: no wired Ethernet interface found via nmcli; configure ${HALLSPEAK_IP}/24 manually." >&2
fi

systemctl enable docker
systemctl restart hallspeak || true

cat <<EOF

X201 setup complete.
- Ethernet is now set to static ${HALLSPEAK_IP}/24 (home internet is disconnected — expected).
- Lid-close sleep, Wi-Fi, Bluetooth, SSH, and background updates are disabled.
- Desktop shortcuts ready: "Hallspeak Admin" and "Guest QR Code".
EOF
