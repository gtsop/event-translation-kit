#!/usr/bin/env bash
# Configure or repair the kit laptop for field operation.
# Idempotent & self-healing: safe to re-run after repo updates (online or offline once packages are installed).
#
# Usage:
#   sudo ./harden.sh [--reselect] [--yes] [--laptop ID] [--router ID] [--wap ID] [--switch ID]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
CONF_DIR="${SCRIPT_DIR}/config"
APP_DIR=/opt/hallspeak

# shellcheck source=scripts/lib/hardware.sh
source "${SCRIPT_DIR}/lib/hardware.sh"

RESELECT=0
AUTO_YES=0
CLI_LAPTOP=""
CLI_ROUTER=""
CLI_WAP=""
CLI_SWITCH=""

while (( $# > 0 )); do
  case "$1" in
    --reselect)
      RESELECT=1
      shift
      ;;
    -y|--yes|--non-interactive)
      AUTO_YES=1
      shift
      ;;
    --laptop)
      CLI_LAPTOP="${2:?--laptop requires a driver ID}"
      shift 2
      ;;
    --router)
      CLI_ROUTER="${2:?--router requires a driver ID}"
      shift 2
      ;;
    --wap)
      CLI_WAP="${2:?--wap requires a driver ID}"
      shift 2
      ;;
    --switch)
      CLI_SWITCH="${2:?--switch requires a driver ID}"
      shift 2
      ;;
    -h|--help)
      sed -n '2,6p' "$0" | sed 's/^# \?//'
      exit 0
      ;;
    *)
      echo "Unknown option: $1 (try --help)" >&2
      exit 1
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo ./harden.sh" >&2
  exit 1
fi

if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  echo "Error: Docker Engine / Compose plugin is not installed yet. Run 'sudo ./install.sh' first." >&2
  exit 1
fi

ensure_hardware_selection "${RESELECT}" "${AUTO_YES}" "${CLI_LAPTOP}" "${CLI_ROUTER}" "${CLI_WAP}" "${CLI_SWITCH}"
load_driver laptop "${LAPTOP_MODEL}"
LAPTOP_NAME="${DRIVER_NAME}"
MAX_WORKERS="${MEDIA_MAX_WORKERS:-${LAPTOP_MEDIA_MAX_WORKERS:-1}}"

HALLSPEAK_IP="${HALLSPEAK_IP:-10.10.10.10}"
RTC_PORT_START="${RTC_PORT_START:-44400}"
RTC_PORT_END="${RTC_PORT_END:-44401}"
HALLSPEAK_ALLOW_SSH="${HALLSPEAK_ALLOW_SSH:-0}"
# TEMP (debug): default 0 keeps Wi-Fi enabled for troubleshooting.
# Flip default to 1 (or run HALLSPEAK_DISABLE_WIFI=1 sudo ./harden.sh) for event lockdown.
HALLSPEAK_DISABLE_WIFI="${HALLSPEAK_DISABLE_WIFI:-0}"

resolve_app_user() {
  local candidate
  for candidate in \
    "${SUDO_USER:-}" \
    "$(logname 2>/dev/null || true)" \
    "$(awk -F= '/^autologin-user=/{print $2; exit}' /etc/lightdm/lightdm.conf.d/50-hallspeak-autologin.conf 2>/dev/null || true)" \
    "$(getent passwd | awk -F: '$3 >= 1000 && $3 < 60000 {print $1; exit}')"
  do
    if [[ -n "${candidate}" && "${candidate}" != "root" ]] && id "${candidate}" >/dev/null 2>&1; then
      printf '%s\n' "${candidate}"
      return 0
    fi
  done
  printf 'root\n'
}

APP_USER="$(resolve_app_user)"

pkg_installed() {
  dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -qx 'install ok installed'
}

# Write content from stdin to $1 in-place (preserving inode for Docker single-file bind mounts).
# Returns 0 if file changed, 1 if already identical.
write_if_changed() {
  local target="$1" mode="${2:-0644}" tmp
  mkdir -p "$(dirname "${target}")"
  tmp="$(mktemp)"
  cat >"${tmp}"
  if [[ -f "${target}" ]] && cmp -s "${tmp}" "${target}"; then
    chmod "${mode}" "${target}"
    rm -f "${tmp}"
    return 1
  fi
  cat "${tmp}" >"${target}"
  chmod "${mode}" "${target}"
  rm -f "${tmp}"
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

echo "==> Ensuring required packages"
missing_pkgs=()
# shellcheck disable=SC2086
for pkg in ufw qrencode zenity python3 ${LAPTOP_EXTRA_PACKAGES:-}; do
  [[ -n "${pkg}" ]] || continue
  pkg_installed "${pkg}" || missing_pkgs+=("${pkg}")
done
if (( ${#missing_pkgs[@]} > 0 )); then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y "${missing_pkgs[@]}"
fi

echo "==> Syncing /opt/hallspeak files and systemd units"
mkdir -p "${APP_DIR}/scripts/lib" "${APP_DIR}/hardware" "${APP_DIR}/data" "${APP_DIR}/desktop"
STACK_CHANGED=0

if write_if_changed "${APP_DIR}/compose.yaml" 0644 <"${CONF_DIR}/compose.yaml"; then
  STACK_CHANGED=1
fi
if [[ "${SCRIPT_DIR}" != "${APP_DIR}/scripts" ]]; then
  rm -rf "${APP_DIR}/scripts"
  mkdir -p "${APP_DIR}/scripts/lib"
  for lib_file in hardware.sh checks.sh tui.py; do
    cp -f "${SCRIPT_DIR}/lib/${lib_file}" "${APP_DIR}/scripts/lib/${lib_file}"
  done
  for helper in kit.sh start-hallspeak.sh detect-public-address.sh open-admin.sh guest-qr.sh wipe-event-data.sh enable-wifi-debug.sh setup-lan-ip.sh configure-router.sh configure-wap.sh configure-switch.sh debug-crash.sh; do
    [[ -f "${SCRIPT_DIR}/${helper}" ]] && cp -f "${SCRIPT_DIR}/${helper}" "${APP_DIR}/scripts/${helper}"
  done
fi
chmod 755 "${APP_DIR}/scripts/"*.sh "${APP_DIR}/scripts/lib/"*

if [[ -d "${REPO_ROOT}/hardware" && "${REPO_ROOT}/hardware" != "${APP_DIR}/hardware" ]]; then
  rm -rf "${APP_DIR}/hardware"
  cp -a "${REPO_ROOT}/hardware" "${APP_DIR}/hardware"
fi
cp -f "${CONF_DIR}/"*.desktop "${APP_DIR}/desktop/"
write_if_changed /etc/systemd/system/hallspeak.service 0644 <"${CONF_DIR}/hallspeak.service" || true
write_if_changed /etc/systemd/system/hallspeak-address-refresh.service 0644 <"${CONF_DIR}/hallspeak-address-refresh.service" || true
write_if_changed /etc/systemd/system/hallspeak-address-refresh.path 0644 <"${CONF_DIR}/hallspeak-address-refresh.path" || true

uid=1000
gid=1000
if [[ "${APP_USER}" != "root" ]] && id "${APP_USER}" >/dev/null 2>&1; then
  uid="$(id -u "${APP_USER}")"
  gid="$(id -g "${APP_USER}")"
fi

desired_env="$(sed \
  -e "s/^PUBLIC_ADDRESS=.*/PUBLIC_ADDRESS=${HALLSPEAK_IP}/" \
  -e "s/^MEDIA_MAX_WORKERS=.*/MEDIA_MAX_WORKERS=${MAX_WORKERS}/" \
  -e "s/^PUID=.*/PUID=${uid}/" \
  -e "s/^PGID=.*/PGID=${gid}/" \
  "${CONF_DIR}/env.kit")"
if printf '%s\n' "${desired_env}" | write_if_changed "${APP_DIR}/.env" 0644; then
  STACK_CHANGED=1
fi

desired_caddy="$(sed "s/10\\.10\\.10\\.10/${HALLSPEAK_IP}/g" "${CONF_DIR}/Caddyfile.kit")"
if printf '%s\n' "${desired_caddy}" | write_if_changed "${APP_DIR}/Caddyfile" 0644; then
  STACK_CHANGED=1
fi

if [[ "${APP_USER}" != "root" ]] && id "${APP_USER}" >/dev/null 2>&1; then
  chown "${APP_USER}:${APP_USER}" "${APP_DIR}" "${APP_DIR}/.env" "${APP_DIR}/Caddyfile" "${APP_DIR}/compose.yaml"
  chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}/scripts" "${APP_DIR}/hardware" "${APP_DIR}/desktop" "${APP_DIR}/data"

  APP_HOME="$(getent passwd "${APP_USER}" | cut -d: -f6)"
  install -d -o "${APP_USER}" -g "${APP_USER}" \
    "${APP_HOME}/Desktop" \
    "${APP_HOME}/.config/autostart" \
    "${APP_HOME}/.local/share/applications"

  install -o "${APP_USER}" -g "${APP_USER}" -m 755 \
    "${APP_DIR}/desktop/hallspeak-admin.desktop" \
    "${APP_HOME}/Desktop/hallspeak-admin.desktop"
  install -o "${APP_USER}" -g "${APP_USER}" -m 755 \
    "${APP_DIR}/desktop/hallspeak-guest-qr.desktop" \
    "${APP_HOME}/Desktop/hallspeak-guest-qr.desktop"
  install -o "${APP_USER}" -g "${APP_USER}" -m 644 \
    "${APP_DIR}/desktop/hallspeak-admin.desktop" \
    "${APP_HOME}/.local/share/applications/hallspeak-admin.desktop"
  install -o "${APP_USER}" -g "${APP_USER}" -m 644 \
    "${APP_DIR}/desktop/hallspeak-guest-qr.desktop" \
    "${APP_HOME}/.local/share/applications/hallspeak-guest-qr.desktop"
  install -o "${APP_USER}" -g "${APP_USER}" -m 644 \
    "${APP_DIR}/desktop/hallspeak-autostart.desktop" \
    "${APP_HOME}/.config/autostart/hallspeak-autostart.desktop"

  trust_desktop_file "${APP_HOME}/Desktop/hallspeak-admin.desktop" "${APP_USER}" "${uid}"
  trust_desktop_file "${APP_HOME}/Desktop/hallspeak-guest-qr.desktop" "${APP_USER}" "${uid}"
fi

driver_laptop_harden "${APP_USER}" "${uid}"

# Clean up any legacy hallspeak.lan entry added by older scripts
if grep -qE '[[:space:]]hallspeak\.lan([[:space:]]|$)' /etc/hosts; then
  sed -i -E '/[[:space:]]hallspeak\.lan([[:space:]]|$)/d' /etc/hosts
fi

echo "==> Disabling lid-close/idle suspend and arming persistent journald (200M cap)"
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1 || true
if write_if_changed /etc/systemd/logind.conf.d/99-hallspeak-nosleep.conf 0644 <<'EOF'; then
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
IdleAction=ignore
EOF
  systemctl kill -s HUP systemd-logind 2>/dev/null || systemctl restart systemd-logind || true
fi

mkdir -p /var/log/journal
systemd-tmpfiles --create --prefix /var/log/journal >/dev/null 2>&1 || true
if write_if_changed /etc/systemd/journald.conf.d/99-hallspeak-persist.conf 0644 <<'EOF'; then
[Journal]
Storage=persistent
SystemMaxUse=200M
EOF
  systemctl restart systemd-journald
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
ufw_status="$(ufw status verbose 2>/dev/null || true)"
expected_v4_rules=4
[[ "${HALLSPEAK_ALLOW_SSH}" == "1" ]] && expected_v4_rules=5
actual_v4_rules="$(grep -Ec '^[0-9]+(:[0-9]+)?/(tcp|udp)[[:space:]]+ALLOW IN' <<<"${ufw_status}" || true)"

ufw_needs_apply=0
if ! grep -q '^Status: active' <<<"${ufw_status}" \
  || ! grep -q '^Default: deny (incoming), allow (outgoing)' <<<"${ufw_status}" \
  || [[ "${actual_v4_rules}" != "${expected_v4_rules}" ]] \
  || ! grep -qE '^80/tcp[[:space:]]+ALLOW IN.*# hallspeak-http' <<<"${ufw_status}" \
  || ! grep -qE '^443/tcp[[:space:]]+ALLOW IN.*# hallspeak-https' <<<"${ufw_status}" \
  || ! grep -qE "^${RTC_PORT_START}:${RTC_PORT_END}/tcp[[:space:]]+ALLOW IN" <<<"${ufw_status}" \
  || ! grep -qE "^${RTC_PORT_START}:${RTC_PORT_END}/udp[[:space:]]+ALLOW IN" <<<"${ufw_status}"; then
  ufw_needs_apply=1
fi
if [[ "${HALLSPEAK_ALLOW_SSH}" == "1" ]] && ! grep -qE '^22/tcp[[:space:]]+ALLOW IN.*# ssh-admin' <<<"${ufw_status}"; then
  ufw_needs_apply=1
fi

if (( ufw_needs_apply == 1 )); then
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
fi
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
  nmcli device set "${ETH_DEV}" managed yes 2>/dev/null || true
  CON_NAME="hallspeak-lan"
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

  # Strip any temporary setup IPs added via setup-lan-ip.sh
  while read -r cidr; do
    [[ -z "${cidr}" || "${cidr}" == "${HALLSPEAK_IP}/24" ]] && continue
    ip addr del "${cidr}" dev "${ETH_DEV}" 2>/dev/null || true
  done < <(ip -4 -o addr show dev "${ETH_DEV}" | awk '{print $4}')
else
  echo "Note: no wired Ethernet interface found via nmcli; configure ${HALLSPEAK_IP}/24 manually." >&2
fi

echo "==> Ensuring Docker & Hallspeak services are running"
systemctl daemon-reload
systemctl unmask docker.service docker.socket hallspeak.service 2>/dev/null || true
systemctl enable --now docker.service

HALLSPEAK_VER="$(awk -F= '/^HALLSPEAK_VERSION=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${APP_DIR}/.env" 2>/dev/null || true)"
HALLSPEAK_VER="${HALLSPEAK_VER:-0.16.1}"
if ! docker image inspect "ghcr.io/simon-vajda/hallspeak:${HALLSPEAK_VER}" >/dev/null 2>&1 \
  || ! docker image inspect "caddy:2" >/dev/null 2>&1; then
  echo "==> Required Docker images missing locally; pulling..."
  (cd "${APP_DIR}" && COMPOSE_PROJECT_NAME=hallspeak docker compose --env-file .env pull)
fi

systemctl enable hallspeak.service
running_count="$(docker ps --filter name='^/hallspeak$' --filter status=running -q | wc -l)"
caddy_count="$(docker ps --filter name='^/hallspeak-caddy$' --filter status=running -q | wc -l)"
if (( STACK_CHANGED == 1 || running_count == 0 || caddy_count == 0 )); then
  (
    cd "${APP_DIR}"
    COMPOSE_PROJECT_NAME=hallspeak docker compose -f "${APP_DIR}/compose.yaml" --env-file "${APP_DIR}/.env" up -d --force-recreate --remove-orphans
  )
fi
systemctl start hallspeak.service

healthy=0
for _ in $(seq 1 15); do
  if curl -skf --max-time 2 "https://127.0.0.1/api/version" >/dev/null 2>&1; then
    healthy=1
    break
  fi
  sleep 1
done

if (( healthy == 0 )); then
  echo "Warning: https://127.0.0.1/api/version did not respond within 15s. Container status:" >&2
  docker ps -a >&2 || true
  docker logs --tail 25 hallspeak >&2 || true
  docker logs --tail 25 hallspeak-caddy >&2 || true
  exit 1
fi

WIFI_MSG="ENABLED (debug mode; set HALLSPEAK_DISABLE_WIFI=1 to lock down)"
[[ "${HALLSPEAK_DISABLE_WIFI}" == "1" ]] && WIFI_MSG="DISABLED (event lockdown)"

cat <<EOF

Laptop (${LAPTOP_NAME}) configuration converged and verified.
- Hallspeak Admin ready at https://${HALLSPEAK_IP}/admin (and https://127.0.0.1/admin)
- Ethernet pinned to ${HALLSPEAK_IP}/24 (active with or without cable; does not hijack Wi-Fi route)
- Wi-Fi: ${WIFI_MSG}
- Desktop shortcuts ready: "Hallspeak Admin" and "Guest QR Code"
EOF
