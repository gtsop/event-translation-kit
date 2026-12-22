#!/usr/bin/env bash
# Configure or repair a ThinkPad X201 for the Hallspeak field kit.
# Idempotent & self-healing: safe to re-run after repo updates (online or offline once packages are installed).
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo ./harden.sh" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
X201_SERVER_DIR="$(cd "${SCRIPT_DIR}/../../../x201-server" 2>/dev/null && pwd || true)"
APP_DIR=/opt/hallspeak

HALLSPEAK_IP="${HALLSPEAK_IP:-10.10.10.10}"
RTC_PORT_START="${RTC_PORT_START:-44400}"
RTC_PORT_END="${RTC_PORT_END:-44401}"
HALLSPEAK_ALLOW_SSH="${HALLSPEAK_ALLOW_SSH:-0}"
# TEMP (debug): default 0 keeps Wi-Fi enabled for troubleshooting.
# Flip default to 1 (or run HALLSPEAK_DISABLE_WIFI=1 sudo ./harden.sh) for event lockdown.
HALLSPEAK_DISABLE_WIFI="${HALLSPEAK_DISABLE_WIFI:-0}"

APP_USER="${SUDO_USER:-$(logname 2>/dev/null || echo root)}"

pkg_installed() {
  dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -qx 'install ok installed'
}

# Write content from stdin to $1; return 0 if file changed, 1 if already identical.
write_if_changed() {
  local target="$1" mode="${2:-0644}" tmp
  mkdir -p "$(dirname "${target}")"
  tmp="$(mktemp)"
  cat >"${tmp}"
  chmod "${mode}" "${tmp}"
  if [[ -f "${target}" ]] && cmp -s "${tmp}" "${target}"; then
    rm -f "${tmp}"
    return 1
  fi
  mv "${tmp}" "${target}"
  return 0
}

trust_desktop_file() {
  local file="$1" user="$2" user_uid="$3"
  [[ -f "${file}" ]] || return 0
  chmod +x "${file}"
  if command -v gio >/dev/null 2>&1; then
    local dbus_addr="unix:path=/run/user/${user_uid}/bus"
    local checksum
    checksum="$(sha256sum "${file}" | awk '{print $1}')"
    sudo -u "${user}" env DBUS_SESSION_BUS_ADDRESS="${dbus_addr}" \
      gio set -t string "${file}" metadata::xfce-exe-checksum "${checksum}" 2>/dev/null || true
    sudo -u "${user}" env DBUS_SESSION_BUS_ADDRESS="${dbus_addr}" \
      gio set "${file}" metadata::trusted true 2>/dev/null || true
  fi
}

echo "==> Ensuring required packages (ufw, qrencode, zenity, lm-sensors)"
missing_pkgs=()
for pkg in ufw qrencode zenity lm-sensors; do
  pkg_installed "${pkg}" || missing_pkgs+=("${pkg}")
done
if (( ${#missing_pkgs[@]} > 0 )); then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y "${missing_pkgs[@]}"
fi

echo "==> Syncing /opt/hallspeak files and systemd units"
mkdir -p "${APP_DIR}/scripts" "${APP_DIR}/data" "${APP_DIR}/desktop"
STACK_CHANGED=0

if [[ -n "${X201_SERVER_DIR}" && -d "${X201_SERVER_DIR}" ]]; then
  if write_if_changed "${APP_DIR}/compose.yaml" 0644 <"${X201_SERVER_DIR}/hallspeak/compose.yaml"; then
    STACK_CHANGED=1
  fi
  cp -f "${X201_SERVER_DIR}/scripts/"*.sh "${APP_DIR}/scripts/"
  cp -f "${X201_SERVER_DIR}/desktop/"*.desktop "${APP_DIR}/desktop/"
  cp -f "${X201_SERVER_DIR}/systemd/hallspeak.service" /etc/systemd/system/
  cp -f "${X201_SERVER_DIR}/systemd/hallspeak-address-refresh.service" /etc/systemd/system/
  cp -f "${X201_SERVER_DIR}/systemd/hallspeak-address-refresh.path" /etc/systemd/system/
fi

cp -f "${SCRIPT_DIR}/guest-qr.sh" "${APP_DIR}/scripts/guest-qr.sh"
chmod 755 "${APP_DIR}/scripts/"*.sh

uid=1000
gid=1000
if [[ "${APP_USER}" != "root" ]] && id "${APP_USER}" >/dev/null 2>&1; then
  uid="$(id -u "${APP_USER}")"
  gid="$(id -g "${APP_USER}")"
fi

# Build desired .env and Caddyfile in memory and only flag STACK_CHANGED if they differ
desired_env="$(sed \
  -e "s/^PUBLIC_ADDRESS=.*/PUBLIC_ADDRESS=${HALLSPEAK_IP}/" \
  -e "s/^PUID=.*/PUID=${uid}/" \
  -e "s/^PGID=.*/PGID=${gid}/" \
  "${SCRIPT_DIR}/env.kit")"
if printf '%s\n' "${desired_env}" | write_if_changed "${APP_DIR}/.env" 0644; then
  STACK_CHANGED=1
fi

desired_caddy="$(sed "s/10\\.10\\.10\\.10/${HALLSPEAK_IP}/g" "${SCRIPT_DIR}/Caddyfile.kit")"
if printf '%s\n' "${desired_caddy}" | write_if_changed "${APP_DIR}/Caddyfile" 0644; then
  STACK_CHANGED=1
fi

if [[ "${APP_USER}" != "root" ]] && id "${APP_USER}" >/dev/null 2>&1; then
  chown "${APP_USER}:${APP_USER}" "${APP_DIR}" "${APP_DIR}/.env" "${APP_DIR}/Caddyfile"
  [[ -f "${APP_DIR}/compose.yaml" ]] && chown "${APP_USER}:${APP_USER}" "${APP_DIR}/compose.yaml"
  chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}/scripts" "${APP_DIR}/desktop" "${APP_DIR}/data"

  APP_HOME="$(getent passwd "${APP_USER}" | cut -d: -f6)"
  install -d -o "${APP_USER}" -g "${APP_USER}" \
    "${APP_HOME}/Desktop" \
    "${APP_HOME}/.config/autostart" \
    "${APP_HOME}/.local/share/applications"

  if [[ -f "${APP_DIR}/desktop/hallspeak-admin.desktop" ]]; then
    install -o "${APP_USER}" -g "${APP_USER}" -m 755 \
      "${APP_DIR}/desktop/hallspeak-admin.desktop" \
      "${APP_HOME}/Desktop/hallspeak-admin.desktop"
    install -o "${APP_USER}" -g "${APP_USER}" -m 644 \
      "${APP_DIR}/desktop/hallspeak-admin.desktop" \
      "${APP_HOME}/.local/share/applications/hallspeak-admin.desktop"
  fi
  if [[ -f "${APP_DIR}/desktop/hallspeak-autostart.desktop" ]]; then
    install -o "${APP_USER}" -g "${APP_USER}" -m 644 \
      "${APP_DIR}/desktop/hallspeak-autostart.desktop" \
      "${APP_HOME}/.config/autostart/hallspeak-autostart.desktop"
  fi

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

  trust_desktop_file "${APP_HOME}/Desktop/hallspeak-admin.desktop" "${APP_USER}" "${uid}"
  trust_desktop_file "${APP_HOME}/Desktop/hallspeak-guest-qr.desktop" "${APP_USER}" "${uid}"
fi

echo "==> Ensuring /etc/hosts entry for hallspeak.lan"
if grep -qE '[[:space:]]hallspeak\.lan([[:space:]]|$)' /etc/hosts; then
  sed -i -E "s/^.*[[:space:]]hallspeak\.lan([[:space:]]|$).*/${HALLSPEAK_IP}\thallspeak.lan/" /etc/hosts
else
  printf '%s\thallspeak.lan\n' "${HALLSPEAK_IP}" >>/etc/hosts
fi

echo "==> Disabling lid-close and idle suspend"
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1 || true
if write_if_changed /etc/systemd/logind.conf.d/99-hallspeak-nosleep.conf 0644 <<'EOF'; then
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
IdleAction=ignore
EOF
  # Reload rather than restart when possible so active GUI sessions aren't disrupted
  systemctl kill -s HUP systemd-logind 2>/dev/null || systemctl restart systemd-logind || true
fi

echo "==> Applying kernel network & IPv6 sysctls"
write_if_changed /etc/sysctl.d/99-hallspeak.conf 0644 <<'EOF' || true
net.core.rmem_max = 26214400
net.core.wmem_max = 26214400
net.core.netdev_max_backlog = 5000
net.ipv4.udp_mem = 65536 131072 262144
net.ipv4.ip_local_port_range = 1024 65535
net.ipv4.ip_forward = 0
net.ipv6.conf.all.disable_ipv6 = 1
net.ipv6.conf.default.disable_ipv6 = 1
EOF
sysctl -p /etc/sysctl.d/99-hallspeak.conf >/dev/null

echo "==> Converging UFW firewall (80, 443, ${RTC_PORT_START}-${RTC_PORT_END})"
ufw --force reset >/dev/null
rm -f /etc/ufw/*.rules.[0-9]* 2>/dev/null || true
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw allow 80/tcp comment 'hallspeak-http' >/dev/null
ufw allow 443/tcp comment 'hallspeak-https' >/dev/null
ufw allow "${RTC_PORT_START}:${RTC_PORT_END}/tcp" comment 'hallspeak-rtc-tcp' >/dev/null
ufw allow "${RTC_PORT_START}:${RTC_PORT_END}/udp" comment 'hallspeak-rtc-udp' >/dev/null
if [[ "${HALLSPEAK_ALLOW_SSH}" == "1" ]]; then
  ufw allow 22/tcp comment 'ssh-admin' >/dev/null
fi
ufw --force enable >/dev/null
ufw status verbose

echo "==> Converging background services and radios"
systemctl disable --now hallspeak-address-refresh.path hallspeak-address-refresh.service 2>/dev/null || true
systemctl disable --now bluetooth.service 2>/dev/null || true
systemctl disable --now cups.service cups.socket cups-browsed.service 2>/dev/null || true
systemctl disable --now avahi-daemon.service avahi-daemon.socket 2>/dev/null || true
systemctl disable --now unattended-upgrades.service 2>/dev/null || true
systemctl disable --now apt-daily.timer apt-daily-upgrade.timer 2>/dev/null || true

if [[ "${HALLSPEAK_ALLOW_SSH}" == "1" ]]; then
  systemctl enable --now ssh.service 2>/dev/null || true
else
  systemctl disable --now ssh.service 2>/dev/null || true
fi

rfkill block bluetooth 2>/dev/null || true
if [[ "${HALLSPEAK_DISABLE_WIFI}" == "1" ]]; then
  nmcli radio wifi off 2>/dev/null || true
  rfkill block wifi 2>/dev/null || true
else
  rfkill unblock wifi 2>/dev/null || true
  rfkill unblock wlan 2>/dev/null || true
  nmcli radio wifi on 2>/dev/null || true
fi

echo "==> Converging wired Ethernet static IP (${HALLSPEAK_IP}/24)"
# Keep 10.10.10.10 active on Ethernet even with no cable plugged in; only restart NM if config changed.
if write_if_changed /etc/NetworkManager/conf.d/99-hallspeak-carrier.conf 0644 <<'EOF'; then
[device-hallspeak-ethernet]
match-device=type:ethernet
ignore-carrier=1
EOF
  systemctl restart NetworkManager
else
  nmcli general reload conf 2>/dev/null || true
fi

ETH_DEV="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
if [[ -n "${ETH_DEV}" ]]; then
  CON_NAME="hallspeak-lan"
  # Deduplicate if multiple connections named hallspeak-lan exist, and disable autoconnect on other Ethernet profiles
  KEEP_UUID=""
  while IFS=: read -r cuuid ctype cname; do
    [[ "${ctype}" == "802-3-ethernet" ]] || continue
    if [[ "${cname}" == "${CON_NAME}" ]]; then
      if [[ -z "${KEEP_UUID}" ]]; then
        KEEP_UUID="${cuuid}"
      else
        nmcli connection delete uuid "${cuuid}" >/dev/null 2>&1 || true
      fi
    else
      nmcli connection modify uuid "${cuuid}" connection.autoconnect no >/dev/null 2>&1 || true
    fi
  done < <(nmcli -t -f UUID,TYPE,NAME connection show 2>/dev/null || true)

  # All hall devices share 10.10.10.0/24; omitting a default gateway/DNS prevents Ethernet
  # from hijacking internet routing or DNS when Wi-Fi is connected for debugging.
  if [[ -z "${KEEP_UUID}" ]]; then
    nmcli connection add type ethernet ifname "${ETH_DEV}" con-name "${CON_NAME}" \
      ipv4.method manual \
      ipv4.addresses "${HALLSPEAK_IP}/24" \
      ipv4.gateway "" \
      ipv4.dns "" \
      ipv4.never-default yes \
      ipv6.method disabled \
      connection.autoconnect yes \
      connection.autoconnect-priority 100 >/dev/null
  else
    nmcli connection modify uuid "${KEEP_UUID}" \
      connection.interface-name "${ETH_DEV}" \
      ipv4.method manual \
      ipv4.addresses "${HALLSPEAK_IP}/24" \
      ipv4.gateway "" \
      ipv4.dns "" \
      ipv4.never-default yes \
      ipv6.method disabled \
      connection.autoconnect yes \
      connection.autoconnect-priority 100
  fi
  nmcli connection up "${CON_NAME}" >/dev/null || true
else
  echo "Note: no wired Ethernet interface found via nmcli; configure ${HALLSPEAK_IP}/24 manually." >&2
fi

echo "==> Ensuring Docker & Hallspeak services are running"
systemctl daemon-reload
systemctl unmask docker.service docker.socket hallspeak.service 2>/dev/null || true
systemctl enable --now docker.service

if [[ -f /etc/systemd/system/hallspeak.service ]]; then
  systemctl enable hallspeak.service
  running_count="$(docker ps --filter name='^/hallspeak$' --filter status=running -q | wc -l)"
  caddy_count="$(docker ps --filter name='^/hallspeak-caddy$' --filter status=running -q | wc -l)"
  if (( STACK_CHANGED == 1 || running_count == 0 || caddy_count == 0 )); then
    (
      cd "${APP_DIR}"
      COMPOSE_PROJECT_NAME=hallspeak docker compose -f "${APP_DIR}/compose.yaml" --env-file "${APP_DIR}/.env" up -d --force-recreate --remove-orphans
    )
    systemctl start hallspeak.service
  else
    systemctl start hallspeak.service
  fi
fi

healthy=0
for _ in $(seq 1 15); do
  if curl -skf --max-time 2 "https://127.0.0.1/" >/dev/null 2>&1; then
    healthy=1
    break
  fi
  sleep 1
done

if (( healthy == 0 )); then
  echo "Warning: https://127.0.0.1/ did not respond within 15s. Container status:" >&2
  docker ps -a >&2 || true
  docker logs --tail 25 hallspeak >&2 || true
  docker logs --tail 25 hallspeak-caddy >&2 || true
  exit 1
fi

WIFI_MSG="ENABLED (debug mode — set HALLSPEAK_DISABLE_WIFI=1 to lock down)"
[[ "${HALLSPEAK_DISABLE_WIFI}" == "1" ]] && WIFI_MSG="DISABLED (event lockdown)"

cat <<EOF

X201 configuration converged and verified.
- Hallspeak HTTPS healthy at https://${HALLSPEAK_IP}/ and https://localhost/
- Ethernet pinned to ${HALLSPEAK_IP}/24 (active with or without cable; does not hijack Wi-Fi route)
- Wi-Fi: ${WIFI_MSG}
- Desktop shortcuts ready: "Hallspeak Admin" and "Guest QR Code"
EOF
