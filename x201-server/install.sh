#!/usr/bin/env bash
# Turn a fresh Ubuntu/Xubuntu amd64 SSD install on the ThinkPad X201 into a
# Hallspeak admin laptop + local server: desktop GUI + Docker Compose stack.
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo ./install.sh" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR=/opt/hallspeak
APP_USER="${SUDO_USER:-$(logname 2>/dev/null || echo root)}"

if [[ "${APP_USER}" == root ]] || ! id "${APP_USER}" >/dev/null 2>&1; then
  echo "Could not detect a normal desktop user. Log in as that user and run: sudo ./install.sh" >&2
  exit 1
fi
APP_HOME="$(getent passwd "${APP_USER}" | cut -d: -f6)"

echo "==> Base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y \
  ca-certificates curl gnupg avahi-daemon \
  apt-transport-https software-properties-common \
  firefox network-manager network-manager-gnome

echo "==> Lightweight desktop (XFCE) for the X201"
# Skip if a graphical session manager is already present (e.g. Xubuntu install).
if ! dpkg -l lightdm >/dev/null 2>&1 && ! dpkg -l gdm3 >/dev/null 2>&1; then
  apt-get install -y xfce4 xfce4-goodies xfce4-terminal lightdm lightdm-gtk-greeter
  systemctl enable lightdm
  systemctl set-default graphical.target
elif ! dpkg -l xfce4 >/dev/null 2>&1 && ! dpkg -l ubuntu-desktop >/dev/null 2>&1 \
  && ! dpkg -l xubuntu-desktop >/dev/null 2>&1; then
  apt-get install -y xfce4 xfce4-goodies xfce4-terminal
fi

# Prefer LightDM auto-login for hall-admin convenience (optional but expected).
if dpkg -l lightdm >/dev/null 2>&1; then
  mkdir -p /etc/lightdm/lightdm.conf.d
  cat >/etc/lightdm/lightdm.conf.d/50-hallspeak-autologin.conf <<EOF
[Seat:*]
autologin-user=${APP_USER}
autologin-user-timeout=0
user-session=xfce
EOF
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "==> Installing Docker Engine"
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
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi

systemctl enable --now docker
systemctl enable --now avahi-daemon
systemctl enable --now NetworkManager || true

echo "==> Hostname hallspeak (mDNS: hallspeak.local)"
hostnamectl set-hostname hallspeak
if grep -qE '^127\.0\.1\.1' /etc/hosts; then
  sed -i 's/^127\.0\.1\.1.*/127.0.1.1\thallspeak/' /etc/hosts
elif ! grep -q $'\thallspeak$' /etc/hosts; then
  echo -e '127.0.1.1\thallspeak' >>/etc/hosts
fi

echo "==> Installing /opt/hallspeak"
mkdir -p "${APP_DIR}/scripts" "${APP_DIR}/data" "${APP_DIR}/desktop"
cp -a "${SCRIPT_DIR}/hallspeak/compose.yaml" "${APP_DIR}/compose.yaml"
cp -a "${SCRIPT_DIR}/hallspeak/Caddyfile" "${APP_DIR}/Caddyfile"
cp -a "${SCRIPT_DIR}/scripts/"*.sh "${APP_DIR}/scripts/"
cp -a "${SCRIPT_DIR}/desktop/"*.desktop "${APP_DIR}/desktop/"
chmod 755 "${APP_DIR}/scripts/"*.sh

if [[ ! -f "${APP_DIR}/.env" ]]; then
  cp "${SCRIPT_DIR}/hallspeak/env.template" "${APP_DIR}/.env"
fi

uid="$(id -u "${APP_USER}")"
gid="$(id -g "${APP_USER}")"
sed -i "s/^PUID=.*/PUID=${uid}/" "${APP_DIR}/.env"
sed -i "s/^PGID=.*/PGID=${gid}/" "${APP_DIR}/.env"
usermod -aG docker "${APP_USER}" || true
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"

echo "==> Desktop shortcut + login autostart"
install -d -o "${APP_USER}" -g "${APP_USER}" \
  "${APP_HOME}/Desktop" \
  "${APP_HOME}/.config/autostart" \
  "${APP_HOME}/.local/share/applications"

install -o "${APP_USER}" -g "${APP_USER}" -m 755 \
  "${APP_DIR}/desktop/hallspeak-admin.desktop" \
  "${APP_HOME}/Desktop/hallspeak-admin.desktop"
install -o "${APP_USER}" -g "${APP_USER}" -m 644 \
  "${APP_DIR}/desktop/hallspeak-admin.desktop" \
  "${APP_HOME}/.local/share/applications/hallspeak-admin.desktop"
install -o "${APP_USER}" -g "${APP_USER}" -m 644 \
  "${APP_DIR}/desktop/hallspeak-autostart.desktop" \
  "${APP_HOME}/.config/autostart/hallspeak-autostart.desktop"

# Mark desktop launcher as trusted on XFCE/GNOME file managers when possible.
if command -v gio >/dev/null 2>&1; then
  sudo -u "${APP_USER}" gio set "${APP_HOME}/Desktop/hallspeak-admin.desktop" \
    metadata::trusted true 2>/dev/null || true
fi
chmod +x "${APP_HOME}/Desktop/hallspeak-admin.desktop"

echo "==> Pre-pulling images (needs network once)"
if ! grep -qE '^PUBLIC_ADDRESS=[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' "${APP_DIR}/.env"; then
  sed -i 's/^PUBLIC_ADDRESS=.*/PUBLIC_ADDRESS=127.0.0.1/' "${APP_DIR}/.env"
fi
(
  cd "${APP_DIR}"
  docker compose --env-file .env pull
)

echo "==> Installing systemd units"
cp "${SCRIPT_DIR}/systemd/hallspeak.service" /etc/systemd/system/
cp "${SCRIPT_DIR}/systemd/hallspeak-address-refresh.service" /etc/systemd/system/
cp "${SCRIPT_DIR}/systemd/hallspeak-address-refresh.path" /etc/systemd/system/
systemctl daemon-reload
systemctl enable hallspeak.service
systemctl enable hallspeak-address-refresh.path

echo "==> Starting Hallspeak"
systemctl restart hallspeak.service
systemctl start hallspeak-address-refresh.path

IP="$(awk -F= '/^PUBLIC_ADDRESS=/{print $2; exit}' "${APP_DIR}/.env")"
cat <<EOF

Installed as an admin laptop + Hallspeak server.

  Desktop: XFCE (auto-login as ${APP_USER})
  Browser opens https://hallspeak.local after login
  Shortcut on the Desktop: "Hallspeak Admin"
  Phones / others: https://hallspeak.local  or  https://${IP}

  Accept the certificate warning once in Firefox.
  First browser visit creates the admin account.

  Wipe for a fresh hall:  sudo ${APP_DIR}/scripts/wipe-event-data.sh

Reboot to verify: SSD boot → desktop → browser → Hallspeak admin.
EOF
