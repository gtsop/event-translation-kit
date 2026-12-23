#!/usr/bin/env bash
# Install or repair the base Hallspeak + Caddy + XFCE desktop setup on the kit laptop.
# Prompts for supported kit hardware on first run (saved to /opt/hallspeak/hardware.conf).
# Safe to run multiple times; preserves existing /opt/hallspeak/data and any harden.sh static config.
#
# Usage:
#   sudo ./install.sh [--reselect] [--yes] [--laptop ID] [--router ID] [--wap ID] [--switch ID]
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
      sed -n '2,7p' "$0" | sed 's/^# \?//'
      exit 0
      ;;
    *)
      echo "Unknown option: $1 (try --help)" >&2
      exit 1
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo ./install.sh" >&2
  exit 1
fi

ensure_hardware_selection "${RESELECT}" "${AUTO_YES}" "${CLI_LAPTOP}" "${CLI_ROUTER}" "${CLI_WAP}" "${CLI_SWITCH}"
load_driver laptop "${LAPTOP_MODEL}"
LAPTOP_NAME="${DRIVER_NAME}"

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
  return 1
}

if ! APP_USER="$(resolve_app_user)"; then
  echo "Could not detect a non-root desktop user. Create or log in as a normal user and run: sudo ./install.sh" >&2
  exit 1
fi

APP_HOME="$(getent passwd "${APP_USER}" | cut -d: -f6)"
uid="$(id -u "${APP_USER}")"
gid="$(id -g "${APP_USER}")"

pkg_installed() {
  dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -qx 'install ok installed'
}

ensure_packages() {
  local missing=() pkg
  for pkg in "$@"; do
    [[ -n "${pkg}" ]] || continue
    if [[ "${pkg}" == "firefox" ]] && command -v firefox >/dev/null 2>&1; then
      continue
    fi
    pkg_installed "${pkg}" || missing+=("${pkg}")
  done
  if (( ${#missing[@]} > 0 )); then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y "${missing[@]}"
  fi
}

set_env_kv() {
  local file="$1" key="$2" val="$3" tmp
  tmp="$(mktemp)"
  awk -v k="${key}" -v v="${val}" '
    BEGIN { done = 0 }
    index($0, k "=") == 1 { print k "=" v; done = 1; next }
    { print }
    END { if (!done) print k "=" v }
  ' "${file}" >"${tmp}"
  cat "${tmp}" >"${file}"
  rm -f "${tmp}"
}

trust_desktop_file() {
  local file="$1"
  [[ -f "${file}" ]] || return 0
  chmod +x "${file}"
  if command -v gio >/dev/null 2>&1; then
    local dbus_addr="unix:path=/run/user/${uid}/bus"
    local checksum
    checksum="$(sha256sum "${file}" | awk '{print $1}')"
    sudo -u "${APP_USER}" env DBUS_SESSION_BUS_ADDRESS="${dbus_addr}" \
      gio set -t string "${file}" metadata::xfce-exe-checksum "${checksum}" 2>/dev/null || true
    sudo -u "${APP_USER}" env DBUS_SESSION_BUS_ADDRESS="${dbus_addr}" \
      gio set "${file}" metadata::trusted true 2>/dev/null || true
  fi
}

echo "==> Ensuring base packages"
# shellcheck disable=SC2086
ensure_packages \
  ca-certificates curl gnupg python3 \
  apt-transport-https software-properties-common \
  firefox network-manager network-manager-gnome \
  qrencode zenity ${LAPTOP_EXTRA_PACKAGES:-}

echo "==> Ensuring lightweight desktop (XFCE)"
if ! pkg_installed lightdm && ! pkg_installed gdm3; then
  ensure_packages xfce4 xfce4-goodies xfce4-terminal lightdm lightdm-gtk-greeter
  systemctl enable lightdm
  systemctl set-default graphical.target
elif ! pkg_installed xfce4 && ! pkg_installed ubuntu-desktop && ! pkg_installed xubuntu-desktop; then
  ensure_packages xfce4 xfce4-goodies xfce4-terminal
fi

if pkg_installed lightdm; then
  mkdir -p /etc/lightdm/lightdm.conf.d
  cat >/etc/lightdm/lightdm.conf.d/50-hallspeak-autologin.conf <<EOF
[Seat:*]
autologin-user=${APP_USER}
autologin-user-timeout=0
user-session=xfce
EOF
fi

if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  echo "==> Installing Docker Engine + Compose plugin"
  install -m 0755 -d /etc/apt/keyrings
  if [[ ! -f /etc/apt/keyrings/docker.asc ]]; then
    . /etc/os-release
    curl -fsSL "https://download.docker.com/linux/${ID}/gpg" -o /etc/apt/keyrings/docker.asc \
      || curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
  fi
  . /etc/os-release
  DOCKER_OS="${ID}"
  if [[ "${ID}" == "linuxmint" || "${ID_LIKE:-}" == *ubuntu* ]]; then
    DOCKER_OS=ubuntu
  fi
  CODENAME="${UBUNTU_CODENAME:-${VERSION_CODENAME}}"
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${DOCKER_OS} ${CODENAME} stable" \
    >/etc/apt/sources.list.d/docker.list
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi

STATIC_CONFIG=""
if [[ -f "${APP_DIR}/.env" ]]; then
  STATIC_CONFIG="$(awk -F= '/^HALLSPEAK_STATIC_CONFIG=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${APP_DIR}/.env" 2>/dev/null || true)"
fi

systemctl unmask docker.service docker.socket 2>/dev/null || true
systemctl enable --now docker
systemctl enable --now NetworkManager || true

echo "==> Hostname hallspeak"
hostnamectl set-hostname hallspeak
if grep -qE '^127\.0\.1\.1[[:space:]]' /etc/hosts; then
  sed -i 's/^127\.0\.1\.1[[:space:]].*/127.0.1.1\thallspeak/' /etc/hosts
else
  printf '127.0.1.1\thallspeak\n' >>/etc/hosts
fi

echo "==> Syncing /opt/hallspeak"
mkdir -p "${APP_DIR}/scripts/lib" "${APP_DIR}/hardware" "${APP_DIR}/data" "${APP_DIR}/desktop"
cat "${CONF_DIR}/compose.yaml" >"${APP_DIR}/compose.yaml"
if [[ "${STATIC_CONFIG}" != "1" || ! -f "${APP_DIR}/Caddyfile" ]]; then
  cat "${CONF_DIR}/Caddyfile.base" >"${APP_DIR}/Caddyfile"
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

if [[ ! -f "${APP_DIR}/.env" ]]; then
  cp "${CONF_DIR}/env.template" "${APP_DIR}/.env"
fi

set_env_kv "${APP_DIR}/.env" "PUID" "${uid}"
set_env_kv "${APP_DIR}/.env" "PGID" "${gid}"
set_env_kv "${APP_DIR}/.env" "MEDIA_MAX_WORKERS" "${LAPTOP_MEDIA_MAX_WORKERS:-1}"
if ! grep -qE '^PUBLIC_ADDRESS=.+$' "${APP_DIR}/.env"; then
  set_env_kv "${APP_DIR}/.env" "PUBLIC_ADDRESS" "127.0.0.1"
fi

driver_laptop_install "${APP_USER}" "${uid}"

usermod -aG docker "${APP_USER}" || true
chown "${APP_USER}:${APP_USER}" "${APP_DIR}" "${APP_DIR}/compose.yaml" "${APP_DIR}/Caddyfile" "${APP_DIR}/.env"
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}/scripts" "${APP_DIR}/hardware" "${APP_DIR}/desktop" "${APP_DIR}/data"

echo "==> Desktop shortcuts + login autostart"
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

trust_desktop_file "${APP_HOME}/Desktop/hallspeak-admin.desktop"
trust_desktop_file "${APP_HOME}/Desktop/hallspeak-guest-qr.desktop"

echo "==> Ensuring Docker images"
HALLSPEAK_VER="$(awk -F= '/^HALLSPEAK_VERSION=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${APP_DIR}/.env" 2>/dev/null || true)"
HALLSPEAK_VER="${HALLSPEAK_VER:-0.16.1}"
HAVE_IMAGES=0
if docker image inspect "ghcr.io/simon-vajda/hallspeak:${HALLSPEAK_VER}" >/dev/null 2>&1 \
  && docker image inspect "caddy:2" >/dev/null 2>&1; then
  HAVE_IMAGES=1
fi

if ! (cd "${APP_DIR}" && COMPOSE_PROJECT_NAME=hallspeak docker compose --env-file .env pull); then
  if [[ "${HAVE_IMAGES}" -eq 1 ]]; then
    echo "Warning: image pull failed (offline?), continuing with cached local images." >&2
  else
    echo "Error: required Docker images are missing and pull failed. Connect to the internet and re-run." >&2
    exit 1
  fi
fi

echo "==> Installing systemd units"
cp -f "${CONF_DIR}/hallspeak.service" /etc/systemd/system/
cp -f "${CONF_DIR}/hallspeak-address-refresh.service" /etc/systemd/system/
cp -f "${CONF_DIR}/hallspeak-address-refresh.path" /etc/systemd/system/
systemctl daemon-reload
systemctl unmask hallspeak.service 2>/dev/null || true
systemctl enable hallspeak.service

if [[ "${STATIC_CONFIG}" == "1" ]]; then
  systemctl disable --now hallspeak-address-refresh.path 2>/dev/null || true
else
  systemctl enable --now hallspeak-address-refresh.path
fi

echo "==> Starting Hallspeak"
systemctl restart hallspeak.service

IP="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${APP_DIR}/.env")"
cat <<EOF

Installed / verified Hallspeak server on laptop (${LAPTOP_NAME}).

  Desktop: XFCE (auto-login as ${APP_USER})
  Shortcuts on the Desktop: "Hallspeak Admin" and "Guest QR Code"
  Admin URL: https://${IP}/admin (or https://127.0.0.1/admin)

  Next step for field kit: sudo ./harden.sh
EOF
