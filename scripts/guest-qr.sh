#!/usr/bin/env bash
# Desktop helper: asks for the Event PIN and creates a guest QR code
# using plain HTTP (http://10.10.10.10/events/<PIN>) so phones get no TLS warning.
set -euo pipefail

if [[ "${EUID}" -eq 0 ]]; then
  if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
    exec sudo -u "${SUDO_USER}" -H env \
      DISPLAY="${DISPLAY:-:0}" \
      XAUTHORITY="${XAUTHORITY:-}" \
      DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u "${SUDO_USER}")/bus}" \
      "$0" "$@"
  fi
  echo "Run as the desktop user (without sudo): ./guest-qr.sh" >&2
  exit 1
fi

for bin in zenity qrencode; do
  if ! command -v "${bin}" >/dev/null 2>&1; then
    echo "Error: '${bin}' is not installed. Run 'sudo ./install.sh' or 'sudo ./harden.sh'." >&2
    exit 1
  fi
done

ENV_FILE="${HALLSPEAK_ENV_FILE:-/opt/hallspeak/.env}"
SERVER_IP="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${ENV_FILE}" 2>/dev/null || true)"
SERVER_IP="${SERVER_IP:-10.10.10.10}"

PIN="$(zenity --entry \
  --title="Create Guest QR Code" \
  --text="Enter the Event PIN shown in Hallspeak (digits only):" \
  --entry-text="" 2>/dev/null || true)"

# Strip spaces or hyphens (e.g. "900 272" -> "900272")
PIN="${PIN//[[:space:]-]/}"

if [[ -z "${PIN}" ]]; then
  exit 0
fi

if [[ ! "${PIN}" =~ ^[0-9]{4,12}$ ]]; then
  zenity --error --title="Invalid PIN" --text="Please enter only the digits of the Event PIN." 2>/dev/null || true
  exit 1
fi

OUT_DIR="${HOME}/Desktop"
mkdir -p "${OUT_DIR}"
OUT_FILE="${OUT_DIR}/Guest-QR-${PIN}.png"
URL="http://${SERVER_IP}/events/${PIN}"

tmp_png="$(mktemp "${OUT_DIR}/.Guest-QR-${PIN}.XXXXXX.png")"
qrencode -s 14 -m 4 -o "${tmp_png}" "${URL}"
chmod 644 "${tmp_png}"
mv -f "${tmp_png}" "${OUT_FILE}"
xdg-open "${OUT_FILE}" >/dev/null 2>&1 &
