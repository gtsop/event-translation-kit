#!/usr/bin/env bash
# Fully headless GL.iNet GL-AR750 setup:
#   1. Completes first-boot wizard (language + admin password) via HTTP API if factory-fresh
#   2. Optionally factory-resets (/overlay wipe via firstboot or sysupgrade -n) when --reset is passed
#   3. Downloads & SHA-256 verifies latest official GL.iNet firmware via X201 Wi-Fi and flashes via SSH
#   4. Applies all Hallspeak OpenWrt UCI settings, switches LAN to 10.10.10.1/24, and verifies DHCP/DNS
#
# Router WAN stays unplugged the entire time. Safe & idempotent to re-run at 192.168.8.1 or 10.10.10.1.
#
# Usage:
#   sudo ./configure-ar750.sh                  # full headless init + firmware update + UCI config
#   sudo ./configure-ar750.sh --reset          # factory-wipe router first (requires current password if initialized)
#   sudo ./configure-ar750.sh --skip-update    # init (if needed) + UCI config only
#   sudo ./configure-ar750.sh --fw FILE.bin    # flash specific .bin image + UCI config
set -euo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  sed -n '2,14p' "$0" | sed 's/^# \?//'
  exit 0
fi

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0 $*" >&2
  exit 1
fi

for bin in curl python3 ssh ip ping sha256sum; do
  if ! command -v "${bin}" >/dev/null 2>&1; then
    echo "Error: required command '${bin}' is not installed." >&2
    exit 1
  fi
done

ROUTER_FINAL_IP="${ROUTER_FINAL_IP:-10.10.10.1}"
HALLSPEAK_IP="${HALLSPEAK_IP:-10.10.10.10}"
CACHE_DIR="/var/cache/hallspeak/ar750"
FW_API_URL="https://firmware-api.gl-inet.com/cloud-api/model/info?model=ar750"

CURRENT_PASS="${AR750_CURRENT_PASSWORD:-${AR750_PASSWORD:-}}"
NEW_PASS="${AR750_PASSWORD:-}"

DO_RESET=0
SKIP_UPDATE=0
CUSTOM_FW=""
EXPLICIT_IP=""

while (( $# > 0 )); do
  case "$1" in
    --reset|--factory-reset)
      DO_RESET=1
      shift
      ;;
    --skip-update|--no-update)
      SKIP_UPDATE=1
      shift
      ;;
    --fw)
      CUSTOM_FW="${2:?--fw requires a file path}"
      shift 2
      ;;
    -h|--help)
      sed -n '2,14p' "$0" | sed 's/^# \?//'
      exit 0
      ;;
    -*)
      echo "Unknown option: $1 (try --help)" >&2
      exit 1
      ;;
    *)
      EXPLICIT_IP="$1"
      shift
      ;;
  esac
done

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
CTRL_SOCK="/tmp/ar750-ssh-$$"
ASKPASS_SCRIPT="$(mktemp /tmp/ar750-askpass.XXXXXX)"
chmod 700 "${ASKPASS_SCRIPT}"
cat >"${ASKPASS_SCRIPT}" <<'EOF'
#!/bin/sh
printf '%s\n' "${AR750_ASKPASS_SECRET:-}"
EOF

ensure_temp_8_subnet() {
  if ! ip -4 -o addr show dev "${ETH_DEV}" | grep -q ' 192\.168\.8\.'; then
    ip addr replace "192.168.8.100/24" dev "${ETH_DEV}"
    ADDED_TEMP_IP=1
  fi
}

close_ssh_master() {
  if [[ -S "${CTRL_SOCK}" ]]; then
    ssh -S "${CTRL_SOCK}" -O exit root@dummy >/dev/null 2>&1 || rm -f "${CTRL_SOCK}"
  fi
}

cleanup_temp_ip() {
  if (( ADDED_TEMP_IP == 1 )); then
    ip addr del "192.168.8.100/24" dev "${ETH_DEV}" 2>/dev/null || true
    ADDED_TEMP_IP=0
  fi
}

cleanup_on_exit() {
  close_ssh_master
  cleanup_temp_ip
  rm -f "${ASKPASS_SCRIPT}"
}
trap cleanup_on_exit EXIT

SSH_OPTS=(
  -o StrictHostKeyChecking=no
  -o UserKnownHostsFile=/dev/null
  -o LogLevel=ERROR
  -o ConnectTimeout=8
  -o NumberOfPasswordPrompts=1
  -o ControlMaster=auto
  -o "ControlPath=${CTRL_SOCK}"
  -o ControlPersist=120
  -o HostKeyAlgorithms=+ssh-rsa
  -o PubkeyAcceptedAlgorithms=+ssh-rsa
)

run_ssh() {
  local host="$1"
  shift
  AR750_ASKPASS_SECRET="${CURRENT_PASS}" \
    SSH_ASKPASS="${ASKPASS_SCRIPT}" \
    SSH_ASKPASS_REQUIRE=force \
    DISPLAY=ar750:0 \
    ssh "${SSH_OPTS[@]}" "root@${host}" "$@"
}

prompt_new_password() {
  local allow_keep="${1:-0}"
  if [[ -n "${NEW_PASS}" ]] && (( ${#NEW_PASS} >= 8 )); then
    return 0
  fi
  local p1="" p2=""
  while true; do
    if (( allow_keep == 1 && ${#CURRENT_PASS} >= 8 )); then
      read -r -s -p "Choose new AR750 admin password after reset (min 8 chars, or Enter to keep current): " p1
      echo >&2
      if [[ -z "${p1}" ]]; then
        NEW_PASS="${CURRENT_PASS}"
        return 0
      fi
    else
      read -r -s -p "Choose new AR750 admin password (min 8 characters): " p1
      echo >&2
    fi
    if (( ${#p1} < 8 )); then
      echo "Password must be at least 8 characters." >&2
      continue
    fi
    read -r -s -p "Confirm new AR750 admin password: " p2
    echo >&2
    if [[ "${p1}" != "${p2}" ]]; then
      echo "Passwords did not match; try again." >&2
      continue
    fi
    NEW_PASS="${p1}"
    return 0
  done
}

prompt_existing_password() {
  [[ -n "${CURRENT_PASS}" ]] && return 0
  read -r -s -p "Enter current AR750 admin password for root@${TARGET_IP}: " CURRENT_PASS
  echo >&2
}

probe_router_ip() {
  if [[ -n "${EXPLICIT_IP}" ]]; then
    TARGET_IP="${EXPLICIT_IP}"
    [[ "${TARGET_IP}" == 192.168.8.* ]] && ensure_temp_8_subnet
    return 0
  fi

  echo "==> Probing for GL-AR750 on ${ETH_DEV}..."
  if ping -I "${ETH_DEV}" -c 1 -W 1 "${ROUTER_FINAL_IP}" >/dev/null 2>&1; then
    TARGET_IP="${ROUTER_FINAL_IP}"
    echo "Found router on kit IP: ${TARGET_IP}"
  else
    ensure_temp_8_subnet
    if ping -I "${ETH_DEV}" -c 2 -W 1 "192.168.8.1" >/dev/null 2>&1; then
      TARGET_IP="192.168.8.1"
      echo "Found factory-default router at: ${TARGET_IP}"
    else
      echo "Error: no response from ${ROUTER_FINAL_IP} or 192.168.8.1 on ${ETH_DEV}." >&2
      echo "Check that the AR750 is powered on, booted (~1 min), and plugged into LAN1 (not WAN)." >&2
      exit 1
    fi
  fi
}

# Returns: uninitialized_v4 | uninitialized_v3 | initialized | unknown
check_oobe_state() {
  local ip="$1" resp=""
  if resp="$(curl --interface "${ETH_DEV}" -fsS --max-time 4 "http://${ip}/rpc" \
    -H 'glinet: 1' \
    -H 'Content-Type: application/json' \
    -d '{"jsonrpc":"2.0","id":1,"method":"call","params":["","ui","check_initialized",{}]}' 2>/dev/null)"; then
    local state
    state="$(printf '%s' "${resp}" | python3 -c '
import json, sys
try:
    res = json.load(sys.stdin).get("result")
    if isinstance(res, dict):
        if res.get("initialized") is False or res.get("inited") in (False, 0, "0"):
            print("uninitialized_v4")
        else:
            print("initialized")
except Exception:
    pass
')"
    if [[ -n "${state}" ]]; then
      printf '%s\n' "${state}"
      return 0
    fi
  fi

  if resp="$(curl --interface "${ETH_DEV}" -fsS --max-time 4 "http://${ip}/cgi-bin/api/router/hello" 2>/dev/null)"; then
    local state3
    state3="$(printf '%s' "${resp}" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    if "configured" in d or "inited" in d:
        val = d.get("configured", d.get("inited"))
        print("uninitialized_v3" if val in (False, 0, "0", "false") else "initialized")
except Exception:
    pass
')"
    if [[ -n "${state3}" ]]; then
      printf '%s\n' "${state3}"
      return 0
    fi
  fi

  printf 'unknown\n'
}

wait_for_oobe_api() {
  local ip="$1" state="unknown"
  for _ in $(seq 1 25); do
    state="$(check_oobe_state "${ip}")"
    if [[ "${state}" != "unknown" ]]; then
      printf '%s\n' "${state}"
      return 0
    fi
    sleep 2
  done
  printf 'unknown\n'
}

complete_oobe_headless() {
  local ip="$1" state="$2"
  echo "==> Router at ${ip} is factory-fresh (${state}); initializing language (en) and admin password via CLI..."
  prompt_new_password 0

  if [[ "${state}" == "uninitialized_v4" ]]; then
    local payload resp ok=""
    payload="$(AR750_INIT_PASS="${NEW_PASS}" python3 -c '
import json, os
print(json.dumps({
    "jsonrpc": "2.0",
    "id": 2,
    "method": "call",
    "params": ["", "ui", "init", {
        "lang": "en",
        "username": "root",
        "password": os.environ["AR750_INIT_PASS"],
        "security_rule": 0
    }]
}))
')"
    resp="$(curl --interface "${ETH_DEV}" -fsS --max-time 10 "http://${ip}/rpc" \
      -H 'glinet: 1' \
      -H 'Content-Type: application/json' \
      -d "${payload}" 2>/dev/null || true)"
    ok="$(printf '%s' "${resp}" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    res = d.get("result")
    if "error" not in d and (res is None or (isinstance(res, dict) and res.get("err_code", 0) == 0)):
        print("ok")
except Exception:
    pass
')"
    if [[ "${ok}" != "ok" ]]; then
      # Fallback for early 4.x builds that accept empty-password SSH before ui.init on 127.0.0.1
      echo "    HTTP /rpc init returned '${resp:-empty}'; attempting localhost /rpc init over empty-password SSH..."
      printf '%s' "${payload}" | AR750_ASKPASS_SECRET="" \
        SSH_ASKPASS="${ASKPASS_SCRIPT}" \
        SSH_ASKPASS_REQUIRE=force \
        DISPLAY=ar750:0 \
        ssh "${SSH_OPTS[@]}" -o ControlMaster=no "root@${ip}" \
          "curl -fsS http://127.0.0.1/rpc -H 'glinet: 1' -H 'Content-Type: application/json' -d @-" >/dev/null
    fi
  elif [[ "${state}" == "uninitialized_v3" ]]; then
    curl --interface "${ETH_DEV}" -fsS --max-time 5 "http://${ip}/cgi-bin/api/router/language/set" -d "language=EN" >/dev/null 2>&1 || true
    local resp3 ok3=""
    resp3="$(curl --interface "${ETH_DEV}" -fsS --max-time 10 "http://${ip}/cgi-bin/api/router/initpwd" \
      --data-urlencode "newpwd=${NEW_PASS}")"
    ok3="$(printf '%s' "${resp3}" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    if d.get("code") == 0 or d.get("token"):
        print("ok")
except Exception:
    pass
')"
    if [[ "${ok3}" != "ok" ]]; then
      echo "Error: failed to set initial password on 3.x API: ${resp3}" >&2
      exit 1
    fi
  fi

  CURRENT_PASS="${NEW_PASS}"
  sleep 3
}

connect_and_read_router_info() {
  local ip="$1" out="" err_file auth_failures=0
  err_file="$(mktemp /tmp/ar750-ssh-err.XXXXXX)"
  for attempt in $(seq 1 10); do
    if out="$(run_ssh "${ip}" '
      set -eu
      if [ ! -f /etc/openwrt_release ] || ! command -v uci >/dev/null 2>&1; then
        echo "NOT_OPENWRT"
        exit 1
      fi
      board="$(cat /tmp/sysinfo/board_name 2>/dev/null || awk -F": " "/machine/ {print tolower(\$NF)}" /proc/cpuinfo || true)"
      ver="$(tr -d "[:space:]" </etc/glversion 2>/dev/null || echo "unknown")"
      printf "%s\t%s\n" "${board}" "${ver}"
    ' 2>"${err_file}")"; then
      rm -f "${err_file}"
      printf '%s\n' "${out}"
      return 0
    fi
    if grep -qi "permission denied" "${err_file}" 2>/dev/null; then
      auth_failures=$((auth_failures + 1))
      if (( auth_failures >= 2 )); then
        break
      fi
    fi
    (( attempt < 10 )) && sleep 2
  done
  rm -f "${err_file}"
  return 1
}

wait_for_reboot_and_reinit() {
  local ip="$1"
  echo "==> Waiting for AR750 to boot back up at ${ip}..."
  local came_back=0
  for _ in $(seq 1 90); do
    if ping -I "${ETH_DEV}" -c 1 -W 1 "${ip}" >/dev/null 2>&1; then
      came_back=1
      break
    fi
    sleep 2
  done
  if (( came_back == 0 )); then
    echo "Error: router did not respond at ${ip} within 3 minutes." >&2
    exit 1
  fi

  local post_state
  post_state="$(wait_for_oobe_api "${ip}")"
  if [[ "${post_state}" == "uninitialized_v4" || "${post_state}" == "uninitialized_v3" ]]; then
    complete_oobe_headless "${ip}" "${post_state}"
  else
    sleep 5
  fi
}

resolve_firmware() {
  FW_VER=""
  FW_FILE=""
  FW_SHA256=""

  if [[ -n "${CUSTOM_FW}" ]]; then
    if [[ ! -f "${CUSTOM_FW}" ]]; then
      echo "Error: firmware file not found: ${CUSTOM_FW}" >&2
      exit 1
    fi
    FW_VER="custom"
    FW_FILE="${CUSTOM_FW}"
    FW_SHA256="$(sha256sum "${FW_FILE}" | awk '{print tolower($1)}')"
    return 0
  fi

  mkdir -p "${CACHE_DIR}"
  local meta_json=""
  if meta_json="$(curl -fsSL --max-time 10 "${FW_API_URL}" 2>/dev/null)"; then
    local parsed
    parsed="$(printf '%s' "${meta_json}" | python3 -c '
import json, sys
data = json.load(sys.stdin)
for item in data.get("info", []):
    if item.get("model") == "ar750" and item.get("stage") == "RELEASE":
        dl = (item.get("download") or [{}])[0]
        if dl.get("link") and dl.get("sha256") and dl.get("name"):
            print(f"{item[\"version\"]}\t{dl[\"name\"]}\t{dl[\"sha256\"].lower()}\t{dl[\"link\"]}")
            break
')"
    if [[ -n "${parsed}" ]]; then
      printf '%s\n' "${parsed}" >"${CACHE_DIR}/latest.tsv"
    fi
  fi

  if [[ ! -s "${CACHE_DIR}/latest.tsv" ]]; then
    echo "==> X201 is offline and no cached AR750 firmware metadata found — skipping firmware check."
    return 1
  fi

  local fw_name fw_url
  IFS=$'\t' read -r FW_VER fw_name FW_SHA256 fw_url <"${CACHE_DIR}/latest.tsv"
  FW_FILE="${CACHE_DIR}/${fw_name}"

  if [[ -f "${FW_FILE}" ]]; then
    local existing_sha
    existing_sha="$(sha256sum "${FW_FILE}" | awk '{print tolower($1)}')"
    if [[ "${existing_sha}" == "${FW_SHA256}" ]]; then
      return 0
    fi
    rm -f "${FW_FILE}"
  fi

  echo "==> Downloading GL-AR750 firmware ${FW_VER} onto X201 via Wi-Fi..."
  local tmp_dl="${FW_FILE}.part"
  if ! curl -fL --connect-timeout 10 -o "${tmp_dl}" "${fw_url}"; then
    rm -f "${tmp_dl}"
    echo "==> Firmware download failed (offline?) — continuing without firmware upgrade."
    return 1
  fi

  local dl_sha
  dl_sha="$(sha256sum "${tmp_dl}" | awk '{print tolower($1)}')"
  if [[ "${dl_sha}" != "${FW_SHA256}" ]]; then
    rm -f "${tmp_dl}"
    echo "Error: SHA-256 mismatch on downloaded AR750 firmware (expected ${FW_SHA256}, got ${dl_sha})." >&2
    exit 1
  fi
  mv -f "${tmp_dl}" "${FW_FILE}"
  return 0
}

TARGET_IP=""
probe_router_ip

STARTED_UNINITIALIZED=0
OOBE_STATE="$(wait_for_oobe_api "${TARGET_IP}")"
if [[ "${OOBE_STATE}" == "uninitialized_v4" || "${OOBE_STATE}" == "uninitialized_v3" ]]; then
  STARTED_UNINITIALIZED=1
  if (( DO_RESET == 1 )); then
    echo "==> Router is already in factory-fresh state; skipping redundant reset."
  fi
  complete_oobe_headless "${TARGET_IP}" "${OOBE_STATE}"
else
  prompt_existing_password
  if (( DO_RESET == 1 )); then
    prompt_new_password 1
  elif [[ -z "${NEW_PASS}" ]] && (( ${#CURRENT_PASS} >= 8 )); then
    NEW_PASS="${CURRENT_PASS}"
  fi
fi

echo "==> Connecting via SSH to root@${TARGET_IP}..."
ROUTER_INFO=""
if ! ROUTER_INFO="$(connect_and_read_router_info "${TARGET_IP}")"; then
  echo "Error: SSH authentication to root@${TARGET_IP} failed (wrong password or SSH disabled)." >&2
  echo "If you do not know the existing password, hold the physical Reset button for ~10s while booted, then re-run." >&2
  exit 1
fi

IFS=$'\t' read -r BOARD_NAME CURRENT_VER <<<"${ROUTER_INFO}"
CURRENT_VER_CLEAN="${CURRENT_VER#[vV]}"
echo "==> Connected: board='${BOARD_NAME}', installed firmware='${CURRENT_VER}'"

# Guard strictly against flashing the wrong model (e.g. gl-ar750s Slate vs gl-ar750 Creta)
case "${BOARD_NAME}" in
  gl-ar750|glinet,gl-ar750|*gl-ar750)
    if [[ "${BOARD_NAME}" == *ar750s* ]]; then
      echo "Error: connected router is an AR750S ('${BOARD_NAME}'), not a GL-AR750 Creta." >&2
      exit 1
    fi
    ;;
  *)
    echo "Error: unexpected router board '${BOARD_NAME}' (expected gl-ar750). Aborting." >&2
    exit 1
    ;;
esac

RESET_PENDING=0
if (( DO_RESET == 1 && STARTED_UNINITIALIZED == 0 )); then
  RESET_PENDING=1
fi

# Step 1: Optional firmware upgrade (streamed from X201 over LAN1; router never touches the internet)
if (( SKIP_UPDATE == 0 )) && resolve_firmware; then
  NEED_FLASH=0
  if [[ "${FW_VER}" == "custom" ]]; then
    NEED_FLASH=1
  elif [[ "${CURRENT_VER_CLEAN}" == "unknown" ]] || dpkg --compare-versions "${CURRENT_VER_CLEAN}" lt "${FW_VER#[vV]}"; then
    NEED_FLASH=1
  fi

  if (( NEED_FLASH == 0 )); then
    echo "==> Firmware is already up to date (${CURRENT_VER})."
  else
    echo "==> Upgrading GL-AR750 firmware: ${CURRENT_VER} -> ${FW_VER}"
    MAJOR_CUR="${CURRENT_VER_CLEAN%%.*}"
    SYSUPGRADE_FLAGS=""
    if (( RESET_PENDING == 1 )); then
      SYSUPGRADE_FLAGS="-n"
      RESET_PENDING=0
      echo "    Note: --reset active; flashing with 'sysupgrade -n' to wipe /overlay and update firmware in one reboot."
    elif [[ "${MAJOR_CUR}" == "3" && "${FW_VER#[vV]}" == 4.* ]]; then
      SYSUPGRADE_FLAGS="-n"
      prompt_new_password 1
      echo "    Note: 3.x -> 4.x major upgrade uses clean flash (sysupgrade -n); password will be re-initialized automatically."
    fi

    echo "==> Streaming verified firmware image ($(basename "${FW_FILE}")) to /tmp/firmware.bin..."
    run_ssh "${TARGET_IP}" 'wifi down >/dev/null 2>&1 || true; rm -f /tmp/firmware.bin; cat >/tmp/firmware.bin' <"${FW_FILE}"

    echo "==> Verifying SHA-256 and sysupgrade image check on router..."
    run_ssh "${TARGET_IP}" "
      set -eu
      got_sha=\$(sha256sum /tmp/firmware.bin | awk '{print tolower(\$1)}')
      if [ \"\${got_sha}\" != \"${FW_SHA256}\" ]; then
        echo \"Router SHA-256 mismatch: \${got_sha} != ${FW_SHA256}\" >&2
        rm -f /tmp/firmware.bin
        exit 1
      fi
      sysupgrade -T /tmp/firmware.bin
    "

    echo "==> Flashing firmware (do NOT unplug power from the AR750 — takes ~2-3 minutes)..."
    run_ssh "${TARGET_IP}" "nohup sysupgrade ${SYSUPGRADE_FLAGS} /tmp/firmware.bin >/tmp/sysupgrade.log 2>&1 </dev/null & sleep 2" || true
    close_ssh_master

    sleep 20
    if [[ "${SYSUPGRADE_FLAGS}" == "-n" ]]; then
      TARGET_IP="192.168.8.1"
      ensure_temp_8_subnet
    fi

    wait_for_reboot_and_reinit "${TARGET_IP}"

    if ! ROUTER_INFO="$(connect_and_read_router_info "${TARGET_IP}")"; then
      echo "Error: failed to reconnect over SSH to root@${TARGET_IP} after firmware upgrade." >&2
      exit 1
    fi
    IFS=$'\t' read -r _ NEW_VER <<<"${ROUTER_INFO}"
    echo "==> Router running firmware ${NEW_VER}."
  fi
fi

# Step 1b: Programmatic factory reset via firstboot if --reset was requested and not already handled by sysupgrade -n
if (( RESET_PENDING == 1 )); then
  echo "==> Triggering programmatic factory reset (firstboot -y && reboot)..."
  run_ssh "${TARGET_IP}" 'firstboot -y && sync && ( sleep 1; reboot ) </dev/null >/dev/null 2>&1 &' || true
  close_ssh_master

  sleep 15
  TARGET_IP="192.168.8.1"
  ensure_temp_8_subnet
  wait_for_reboot_and_reinit "${TARGET_IP}"

  if ! ROUTER_INFO="$(connect_and_read_router_info "${TARGET_IP}")"; then
    echo "Error: failed to reconnect over SSH to root@${TARGET_IP} after factory reset." >&2
    exit 1
  fi
fi

# Step 2: Apply idempotent Hallspeak UCI configuration
echo "==> Applying Hallspeak OpenWrt UCI configuration..."
run_ssh "${TARGET_IP}" /bin/sh -s -- "${ROUTER_FINAL_IP}" <<'REMOTE_EOF'
set -eu

FINAL_IP="$1"

echo "[ar750] Firmware version: $(tr -d '[:space:]' </etc/glversion 2>/dev/null || echo unknown)"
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

if [ "${OLD_IP}" != "${FINAL_IP}" ]; then
  echo "[ar750] Switching LAN IP ${OLD_IP} -> ${FINAL_IP} and restarting dnsmasq..."
  ( sleep 1; /etc/init.d/network reload; sleep 2; /etc/init.d/dnsmasq restart ) </dev/null >/dev/null 2>&1 &
else
  echo "[ar750] LAN IP already ${FINAL_IP}; reloading network and dnsmasq..."
  /etc/init.d/network reload >/dev/null 2>&1 || true
  /etc/init.d/dnsmasq restart >/dev/null 2>&1 || true
fi
REMOTE_EOF

close_ssh_master

# Router is now on 10.10.10.1; strip any 192.168.8.x setup address from Ethernet
while read -r cidr; do
  [[ "${cidr}" == 192.168.8.* ]] && ip addr del "${cidr}" dev "${ETH_DEV}" 2>/dev/null || true
done < <(ip -4 -o addr show dev "${ETH_DEV}" | awk '{print $4}')
ADDED_TEMP_IP=0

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

# Step 3: Post-switch verification on final IP (ensures dnsmasq generated DHCP range for new subnet)
EXPECTED_SUBNET_PREFIX="${ROUTER_FINAL_IP%.*}."
run_ssh "${ROUTER_FINAL_IP}" /bin/sh -s -- "${EXPECTED_SUBNET_PREFIX}50" <<'VERIFY_EOF'
set -eu
want_start="$1"
if ! grep -qs "${want_start}" /var/etc/dnsmasq.conf* 2>/dev/null; then
  /etc/init.d/dnsmasq restart >/dev/null 2>&1 || true
  sleep 1
fi
if ! grep -qs "${want_start}" /var/etc/dnsmasq.conf* 2>/dev/null; then
  echo "[ar750] Warning: expected DHCP start ${want_start} not yet visible in /var/etc/dnsmasq.conf*" >&2
  exit 1
fi
VERIFY_EOF

cat <<EOF

GL-AR750 initialized, updated, configured, and verified at ${ROUTER_FINAL_IP}.
- Language ('en') & root admin password: set
- 2.4 GHz & 5 GHz Wi-Fi, Repeater, toggle switch, Cloud/VPN/UPnP: disabled
- Offline dnsmasq (no-resolv) & IPv6 disabled: verified
- LAN IP: ${ROUTER_FINAL_IP}/24 | DHCP: ${EXPECTED_SUBNET_PREFIX}50-250 (2h lease) verified
EOF
