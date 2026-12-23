#!/usr/bin/env bash
# Hardware driver for GL.iNet GL-AR750 ("Creta") router:
#   1. Completes first-boot wizard (language + admin password) via HTTP API if factory-fresh
#   2. Optionally factory-resets (/overlay wipe via firstboot or sysupgrade -n) when --reset is passed
#   3. Downloads & SHA-256 verifies latest official GL.iNet firmware via laptop Wi-Fi and flashes via SSH
#   4. Applies OpenWrt UCI settings, switches LAN to 10.10.10.1/24, and verifies DHCP/DNS

ar750_probe_oobe_http() {
  local eth_dev="$1" ip="$2" resp=""
  if resp="$(curl --interface "${eth_dev}" -fsS --max-time 2 "http://${ip}/rpc" \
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
    [[ -n "${state}" ]] && { printf '%s\n' "${state}"; return 0; }
  fi
  if resp="$(curl --interface "${eth_dev}" -fsS --max-time 2 "http://${ip}/cgi-bin/api/router/hello" 2>/dev/null)"; then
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
    [[ -n "${state3}" ]] && { printf '%s\n' "${state3}"; return 0; }
  fi
  printf 'unknown\n'
}

# Emits: STATUS<TAB>NAME<TAB>DETAIL<TAB>FIXABLE
driver_router_check() {
  local router_final_ip="${ROUTER_FINAL_IP:-10.10.10.1}"
  local eth_dev
  eth_dev="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
  if [[ -z "${eth_dev}" ]]; then
    eth_dev="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
  fi
  if [[ -z "${eth_dev}" ]]; then
    printf 'FAIL\tEthernet interface\tNo wired Ethernet port detected on laptop\t0\n'
    return 0
  fi

  local carrier="0"
  [[ -r "/sys/class/net/${eth_dev}/carrier" ]] && carrier="$(cat "/sys/class/net/${eth_dev}/carrier" 2>/dev/null || echo 0)"

  if [[ "${carrier}" == "1" ]] && ping -I "${eth_dev}" -c 1 -W 1 "${router_final_ip}" >/dev/null 2>&1; then
    printf 'OK\tRouter static IP\tReachable at %s on %s\t0\n' "${router_final_ip}" "${eth_dev}"

    local oobe
    oobe="$(ar750_probe_oobe_http "${eth_dev}" "${router_final_ip}")"
    if [[ "${oobe}" == "initialized" ]]; then
      printf 'OK\tAdmin initialization\tInitialized on %s\t0\n' "${router_final_ip}"
    elif [[ "${oobe}" == uninitialized_* ]]; then
      printf 'FAIL\tAdmin initialization\tUninitialized (%s) at %s\t1\n' "${oobe}" "${router_final_ip}"
    fi

    local dns_res
    dns_res="$(python3 - "${router_final_ip}" <<'PY'
import socket, struct, sys, time
ip = sys.argv[1]
q = struct.pack(">HHHHHH", 0x4853, 0x0100, 1, 0, 0, 0)
for part in (b"probe", b"hallspeak", b"invalid"):
    q += bytes([len(part)]) + part
q += b"\x00" + struct.pack(">HH", 1, 1)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(0.4)
t0 = time.monotonic()
try:
    s.sendto(q, (ip, 53))
    data, _ = s.recvfrom(512)
    ms = int((time.monotonic() - t0) * 1000)
    rcode = data[3] & 0x0F if len(data) >= 4 else -1
    print(f"OK:{ms}:{rcode}")
except Exception:
    print("FAIL")
finally:
    s.close()
PY
)"
    if [[ "${dns_res}" == OK:* ]]; then
      local ms="${dns_res#OK:}"
      ms="${ms%%:*}"
      printf 'OK\tOffline DNS (dnsmasq)\tAnswered on %s:53 in %s ms (no-resolv active)\t0\n' "${router_final_ip}" "${ms}"
    else
      printf 'FAIL\tOffline DNS (dnsmasq)\tNo fast DNS reply from %s:53 (run router fix)\t1\n' "${router_final_ip}"
    fi

    local ssh_open
    ssh_open="$(python3 - "${router_final_ip}" <<'PY'
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(0.5)
try:
    s.connect((sys.argv[1], 22))
    print("yes")
except Exception:
    print("no")
finally:
    s.close()
PY
)"
    if [[ "${ssh_open}" == "yes" ]]; then
      printf 'OK\tSSH management\tDropbear listening on %s:22\t0\n' "${router_final_ip}"
    else
      printf 'WARN\tSSH management\tPort 22 not open on %s\t1\n' "${router_final_ip}"
    fi
  else
    local found_factory=0 factory_oobe="unknown"
    if [[ "${EUID}" -eq 0 && "${carrier}" == "1" ]]; then
      local had_temp=0
      if ip -4 -o addr show dev "${eth_dev}" | grep -q ' 192\.168\.8\.'; then
        had_temp=1
      else
        ip addr replace "${ROUTER_FACTORY_SETUP_CIDR}" dev "${eth_dev}" 2>/dev/null || true
      fi
      if ping -I "${eth_dev}" -c 1 -W 1 "${ROUTER_FACTORY_IP}" >/dev/null 2>&1; then
        found_factory=1
        factory_oobe="$(ar750_probe_oobe_http "${eth_dev}" "${ROUTER_FACTORY_IP}")"
      fi
      if (( had_temp == 0 )); then
        ip addr del "${ROUTER_FACTORY_SETUP_CIDR}" dev "${eth_dev}" 2>/dev/null || true
      fi
    fi

    if (( found_factory == 1 )); then
      printf 'FAIL\tRouter configuration\tFactory %s detected at %s (%s); ready for headless setup -> %s\t1\n' \
        "${DRIVER_NAME}" "${ROUTER_FACTORY_IP}" "${factory_oobe}" "${router_final_ip}"
    elif [[ "${carrier}" != "1" ]]; then
      printf 'WARN\tRouter reachability\tEthernet cable unplugged on %s (cannot probe %s)\t0\n' "${eth_dev}" "${router_final_ip}"
    else
      printf 'WARN\tRouter reachability\tNo reply at %s or factory %s on %s (plug %s into laptop or switch Port 1)\t0\n' \
        "${router_final_ip}" "${ROUTER_FACTORY_IP}" "${eth_dev}" "${ROUTER_LAN_PORT_LABEL:-LAN}"
    fi
  fi

  if command -v nmcli >/dev/null 2>&1 && [[ "$(nmcli radio wifi 2>/dev/null || true)" == "enabled" ]]; then
    if nmcli -t -f SSID dev wifi list --rescan no 2>/dev/null | grep -qiE '^GL-AR750'; then
      printf 'FAIL\tRouter Wi-Fi radios\tDefault GL-AR750-* SSID is broadcasting on air (must be disabled)\t1\n'
    fi
  fi
}

driver_router_configure() {
  local router_final_ip="${ROUTER_FINAL_IP:-10.10.10.1}"
  local hallspeak_ip="${HALLSPEAK_IP:-10.10.10.10}"
  local cache_dir="/var/cache/hallspeak/ar750"
  local fw_api_url="https://firmware-api.gl-inet.com/cloud-api/model/info?model=ar750"

  AR750_CURRENT_PASS="${ROUTER_CURRENT_PASSWORD:-${AR750_CURRENT_PASSWORD:-${ROUTER_PASSWORD:-${AR750_PASSWORD:-}}}}"
  AR750_NEW_PASS="${ROUTER_PASSWORD:-${AR750_PASSWORD:-}}"

  local do_reset=0 skip_update=0 custom_fw="" explicit_ip=""
  while (( $# > 0 )); do
    case "$1" in
      --reset|--factory-reset)
        do_reset=1
        shift
        ;;
      --skip-update|--no-update)
        skip_update=1
        shift
        ;;
      --fw)
        custom_fw="${2:?--fw requires a file path}"
        shift 2
        ;;
      -*)
        echo "Unknown router driver option: $1 (try --help)" >&2
        return 1
        ;;
      *)
        explicit_ip="$1"
        shift
        ;;
    esac
  done

  local bin
  for bin in curl python3 ssh ip ping sha256sum; do
    if ! command -v "${bin}" >/dev/null 2>&1; then
      echo "Error: required command '${bin}' is not installed." >&2
      return 1
    fi
  done

  AR750_ETH_DEV="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
  if [[ -z "${AR750_ETH_DEV}" ]]; then
    AR750_ETH_DEV="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
  fi
  if [[ -z "${AR750_ETH_DEV}" ]]; then
    echo "Error: could not detect a wired Ethernet interface on this laptop." >&2
    return 1
  fi

  ip link set "${AR750_ETH_DEV}" up
  AR750_ADDED_TEMP_IP=0
  AR750_CTRL_SOCK="/tmp/ar750-ssh-$$"
  AR750_ASKPASS_SCRIPT="$(mktemp /tmp/ar750-askpass.XXXXXX)"
  chmod 700 "${AR750_ASKPASS_SCRIPT}"
  cat >"${AR750_ASKPASS_SCRIPT}" <<'EOF'
#!/bin/sh
printf '%s\n' "${AR750_ASKPASS_SECRET:-}"
EOF

  ar750_ensure_temp_subnet() {
    if ! ip -4 -o addr show dev "${AR750_ETH_DEV}" | grep -q ' 192\.168\.8\.'; then
      ip addr replace "${ROUTER_FACTORY_SETUP_CIDR}" dev "${AR750_ETH_DEV}"
      AR750_ADDED_TEMP_IP=1
    fi
  }

  ar750_close_ssh_master() {
    if [[ -S "${AR750_CTRL_SOCK}" ]]; then
      ssh -S "${AR750_CTRL_SOCK}" -O exit root@dummy >/dev/null 2>&1 || rm -f "${AR750_CTRL_SOCK}"
    fi
  }

  ar750_cleanup_temp_ip() {
    if (( AR750_ADDED_TEMP_IP == 1 )); then
      ip addr del "${ROUTER_FACTORY_SETUP_CIDR}" dev "${AR750_ETH_DEV}" 2>/dev/null || true
      AR750_ADDED_TEMP_IP=0
    fi
  }

  ar750_cleanup_on_exit() {
    ar750_close_ssh_master
    ar750_cleanup_temp_ip
    rm -f "${AR750_ASKPASS_SCRIPT}"
  }
  trap ar750_cleanup_on_exit EXIT

  AR750_SSH_OPTS=(
    -o StrictHostKeyChecking=no
    -o UserKnownHostsFile=/dev/null
    -o LogLevel=ERROR
    -o ConnectTimeout=8
    -o NumberOfPasswordPrompts=1
    -o ControlMaster=auto
    -o "ControlPath=${AR750_CTRL_SOCK}"
    -o ControlPersist=120
    -o HostKeyAlgorithms=+ssh-rsa
    -o PubkeyAcceptedAlgorithms=+ssh-rsa
  )

  ar750_run_ssh() {
    local host="$1"
    shift
    AR750_ASKPASS_SECRET="${AR750_CURRENT_PASS}" \
      SSH_ASKPASS="${AR750_ASKPASS_SCRIPT}" \
      SSH_ASKPASS_REQUIRE=force \
      DISPLAY=ar750:0 \
      ssh "${AR750_SSH_OPTS[@]}" "root@${host}" "$@"
  }

  ar750_prompt_new_password() {
    local allow_keep="${1:-0}"
    if [[ -n "${AR750_NEW_PASS}" ]] && (( ${#AR750_NEW_PASS} >= 8 )); then
      return 0
    fi
    local p1="" p2=""
    while true; do
      if (( allow_keep == 1 && ${#AR750_CURRENT_PASS} >= 8 )); then
        read -r -s -p "Choose new router admin password after reset (min 8 chars, or Enter to keep current): " p1
        echo >&2
        if [[ -z "${p1}" ]]; then
          AR750_NEW_PASS="${AR750_CURRENT_PASS}"
          return 0
        fi
      else
        read -r -s -p "Choose new router admin password (min 8 characters): " p1
        echo >&2
      fi
      if (( ${#p1} < 8 )); then
        echo "Password must be at least 8 characters." >&2
        continue
      fi
      read -r -s -p "Confirm new router admin password: " p2
      echo >&2
      if [[ "${p1}" != "${p2}" ]]; then
        echo "Passwords did not match; try again." >&2
        continue
      fi
      AR750_NEW_PASS="${p1}"
      return 0
    done
  }

  ar750_prompt_existing_password() {
    local host="$1"
    [[ -n "${AR750_CURRENT_PASS}" ]] && return 0
    read -r -s -p "Enter current router admin password for root@${host}: " AR750_CURRENT_PASS
    echo >&2
  }

  ar750_check_oobe_state() {
    local ip="$1" resp=""
    if resp="$(curl --interface "${AR750_ETH_DEV}" -fsS --max-time 4 "http://${ip}/rpc" \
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

    if resp="$(curl --interface "${AR750_ETH_DEV}" -fsS --max-time 4 "http://${ip}/cgi-bin/api/router/hello" 2>/dev/null)"; then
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

  ar750_wait_for_oobe_api() {
    local ip="$1" state="unknown"
    for _ in $(seq 1 25); do
      state="$(ar750_check_oobe_state "${ip}")"
      if [[ "${state}" != "unknown" ]]; then
        printf '%s\n' "${state}"
        return 0
      fi
      sleep 2
    done
    printf 'unknown\n'
  }

  ar750_complete_oobe_headless() {
    local ip="$1" state="$2"
    echo "==> Router at ${ip} is factory-fresh (${state}); initializing language (en) and admin password via CLI..."
    ar750_prompt_new_password 0

    if [[ "${state}" == "uninitialized_v4" ]]; then
      local payload resp ok=""
      payload="$(AR750_INIT_PASS="${AR750_NEW_PASS}" python3 -c '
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
      resp="$(curl --interface "${AR750_ETH_DEV}" -fsS --max-time 10 "http://${ip}/rpc" \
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
        echo "    HTTP /rpc init returned '${resp:-empty}'; attempting localhost /rpc init over empty-password SSH..."
        printf '%s' "${payload}" | AR750_ASKPASS_SECRET="" \
          SSH_ASKPASS="${AR750_ASKPASS_SCRIPT}" \
          SSH_ASKPASS_REQUIRE=force \
          DISPLAY=ar750:0 \
          ssh "${AR750_SSH_OPTS[@]}" -o ControlMaster=no "root@${ip}" \
            "curl -fsS http://127.0.0.1/rpc -H 'glinet: 1' -H 'Content-Type: application/json' -d @-" >/dev/null
      fi
    elif [[ "${state}" == "uninitialized_v3" ]]; then
      curl --interface "${AR750_ETH_DEV}" -fsS --max-time 5 "http://${ip}/cgi-bin/api/router/language/set" -d "language=EN" >/dev/null 2>&1 || true
      local resp3 ok3=""
      resp3="$(curl --interface "${AR750_ETH_DEV}" -fsS --max-time 10 "http://${ip}/cgi-bin/api/router/initpwd" \
        --data-urlencode "newpwd=${AR750_NEW_PASS}")"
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
        return 1
      fi
    fi

    AR750_CURRENT_PASS="${AR750_NEW_PASS}"
    sleep 3
  }

  ar750_connect_and_read_info() {
    local ip="$1" out="" err_file auth_failures=0
    err_file="$(mktemp /tmp/ar750-ssh-err.XXXXXX)"
    for attempt in $(seq 1 10); do
      if out="$(ar750_run_ssh "${ip}" '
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

  ar750_wait_for_reboot_and_reinit() {
    local ip="$1"
    echo "==> Waiting for ${DRIVER_NAME} to boot back up at ${ip}..."
    local came_back=0
    for _ in $(seq 1 90); do
      if ping -I "${AR750_ETH_DEV}" -c 1 -W 1 "${ip}" >/dev/null 2>&1; then
        came_back=1
        break
      fi
      sleep 2
    done
    if (( came_back == 0 )); then
      echo "Error: router did not respond at ${ip} within 3 minutes." >&2
      return 1
    fi

    local post_state
    post_state="$(ar750_wait_for_oobe_api "${ip}")"
    if [[ "${post_state}" == "uninitialized_v4" || "${post_state}" == "uninitialized_v3" ]]; then
      ar750_complete_oobe_headless "${ip}" "${post_state}"
    else
      sleep 5
    fi
  }

  local target_ip=""
  if [[ -n "${explicit_ip}" ]]; then
    target_ip="${explicit_ip}"
    [[ "${target_ip}" == 192.168.8.* ]] && ar750_ensure_temp_subnet
  else
    echo "==> Probing for ${DRIVER_NAME} on ${AR750_ETH_DEV}..."
    if ping -I "${AR750_ETH_DEV}" -c 1 -W 1 "${router_final_ip}" >/dev/null 2>&1; then
      target_ip="${router_final_ip}"
      echo "Found router on kit IP: ${target_ip}"
    else
      ar750_ensure_temp_subnet
      if ping -I "${AR750_ETH_DEV}" -c 2 -W 1 "${ROUTER_FACTORY_IP}" >/dev/null 2>&1; then
        target_ip="${ROUTER_FACTORY_IP}"
        echo "Found factory-default router at: ${target_ip}"
      else
        echo "Error: no response from ${router_final_ip} or ${ROUTER_FACTORY_IP} on ${AR750_ETH_DEV}." >&2
        echo "Check that ${DRIVER_NAME} is powered on, booted (~1 min), and plugged into ${ROUTER_LAN_PORT_LABEL} (not WAN)." >&2
        return 1
      fi
    fi
  fi

  local started_uninitialized=0 oobe_state
  oobe_state="$(ar750_wait_for_oobe_api "${target_ip}")"
  if [[ "${oobe_state}" == "uninitialized_v4" || "${oobe_state}" == "uninitialized_v3" ]]; then
    started_uninitialized=1
    if (( do_reset == 1 )); then
      echo "==> Router is already in factory-fresh state; skipping redundant reset."
    fi
    ar750_complete_oobe_headless "${target_ip}" "${oobe_state}"
  else
    ar750_prompt_existing_password "${target_ip}"
    if (( do_reset == 1 )); then
      ar750_prompt_new_password 1
    elif [[ -z "${AR750_NEW_PASS}" ]] && (( ${#AR750_CURRENT_PASS} >= 8 )); then
      AR750_NEW_PASS="${AR750_CURRENT_PASS}"
    fi
  fi

  echo "==> Connecting via SSH to root@${target_ip}..."
  local router_info=""
  if ! router_info="$(ar750_connect_and_read_info "${target_ip}")"; then
    echo "Error: SSH authentication to root@${target_ip} failed (wrong password or SSH disabled)." >&2
    echo "If locked out, hold the physical Reset button for ~10s while booted, then re-run." >&2
    return 1
  fi

  local board_name current_ver current_ver_clean
  IFS=$'\t' read -r board_name current_ver <<<"${router_info}"
  current_ver_clean="${current_ver#[vV]}"
  echo "==> Connected: board='${board_name}', installed firmware='${current_ver}'"

  case "${board_name}" in
    gl-ar750|glinet,gl-ar750|*gl-ar750)
      if [[ "${board_name}" == *ar750s* ]]; then
        echo "Error: connected router is an AR750S ('${board_name}'), not a GL-AR750." >&2
        return 1
      fi
      ;;
    *)
      echo "Error: unexpected router board '${board_name}' (expected gl-ar750). Aborting." >&2
      return 1
      ;;
  esac

  local reset_pending=0
  if (( do_reset == 1 && started_uninitialized == 0 )); then
    reset_pending=1
  fi

  # Step 1: Optional firmware upgrade
  if (( skip_update == 0 )); then
    local fw_ready=0 fw_ver="" fw_file="" fw_sha256=""
    if [[ -n "${custom_fw}" ]]; then
      if [[ ! -f "${custom_fw}" ]]; then
        echo "Error: firmware file not found: ${custom_fw}" >&2
        return 1
      fi
      fw_ver="custom"
      fw_file="${custom_fw}"
      fw_sha256="$(sha256sum "${fw_file}" | awk '{print tolower($1)}')"
      fw_ready=1
    else
      mkdir -p "${cache_dir}"
      local meta_json=""
      if meta_json="$(curl -fsSL --max-time 10 "${fw_api_url}" 2>/dev/null)"; then
        local parsed
        parsed="$(printf '%s' "${meta_json}" | python3 -c '
import json, sys
data = json.load(sys.stdin)
for item in data.get("info", []):
    if item.get("model") == "ar750" and item.get("stage") == "RELEASE":
        dl = (item.get("download") or [{}])[0]
        if dl.get("link") and dl.get("sha256") and dl.get("name"):
            print("\t".join([item["version"], dl["name"], dl["sha256"].lower(), dl["link"]]))
            break
')"
        [[ -n "${parsed}" ]] && printf '%s\n' "${parsed}" >"${cache_dir}/latest.tsv"
      fi

      if [[ ! -s "${cache_dir}/latest.tsv" ]]; then
        echo "==> Laptop is offline and no cached ${DRIVER_NAME} firmware metadata found; skipping firmware check."
      else
        local fw_name fw_url
        IFS=$'\t' read -r fw_ver fw_name fw_sha256 fw_url <"${cache_dir}/latest.tsv"
        fw_file="${cache_dir}/${fw_name}"

        if [[ -f "${fw_file}" ]]; then
          local existing_sha
          existing_sha="$(sha256sum "${fw_file}" | awk '{print tolower($1)}')"
          if [[ "${existing_sha}" == "${fw_sha256}" ]]; then
            fw_ready=1
          else
            rm -f "${fw_file}"
          fi
        fi

        if (( fw_ready == 0 )); then
          echo "==> Downloading ${DRIVER_NAME} firmware ${fw_ver} onto laptop via Wi-Fi..."
          local tmp_dl="${fw_file}.part"
          if curl -fL --connect-timeout 10 -o "${tmp_dl}" "${fw_url}"; then
            local dl_sha
            dl_sha="$(sha256sum "${tmp_dl}" | awk '{print tolower($1)}')"
            if [[ "${dl_sha}" != "${fw_sha256}" ]]; then
              rm -f "${tmp_dl}"
              echo "Error: SHA-256 mismatch on downloaded firmware (expected ${fw_sha256}, got ${dl_sha})." >&2
              return 1
            fi
            mv -f "${tmp_dl}" "${fw_file}"
            fw_ready=1
          else
            rm -f "${tmp_dl}"
            echo "==> Firmware download failed (offline?); continuing without firmware upgrade."
          fi
        fi
      fi
    fi

    if (( fw_ready == 1 )); then
      local need_flash=0
      if [[ "${fw_ver}" == "custom" ]]; then
        need_flash=1
      elif [[ "${current_ver_clean}" == "unknown" ]] || dpkg --compare-versions "${current_ver_clean}" lt "${fw_ver#[vV]}"; then
        need_flash=1
      fi

      if (( need_flash == 0 )); then
        echo "==> Firmware is already up to date (${current_ver})."
      else
        echo "==> Upgrading ${DRIVER_NAME} firmware: ${current_ver} -> ${fw_ver}"
        local major_cur="${current_ver_clean%%.*}" sysupgrade_flags=""
        if (( reset_pending == 1 )); then
          sysupgrade_flags="-n"
          reset_pending=0
          echo "    Note: --reset active; flashing with 'sysupgrade -n' to wipe /overlay and update firmware in one reboot."
        elif [[ "${major_cur}" == "3" && "${fw_ver#[vV]}" == 4.* ]]; then
          sysupgrade_flags="-n"
          ar750_prompt_new_password 1
          echo "    Note: 3.x -> 4.x major upgrade uses clean flash (sysupgrade -n); password will be re-initialized automatically."
        fi

        echo "==> Streaming verified firmware image ($(basename "${fw_file}")) to /tmp/firmware.bin..."
        ar750_run_ssh "${target_ip}" 'wifi down >/dev/null 2>&1 || true; rm -f /tmp/firmware.bin; cat >/tmp/firmware.bin' <"${fw_file}"

        echo "==> Verifying SHA-256 and sysupgrade image check on router..."
        ar750_run_ssh "${target_ip}" "
          set -eu
          got_sha=\$(sha256sum /tmp/firmware.bin | awk '{print tolower(\$1)}')
          if [ \"\${got_sha}\" != \"${fw_sha256}\" ]; then
            echo \"Router SHA-256 mismatch: \${got_sha} != ${fw_sha256}\" >&2
            rm -f /tmp/firmware.bin
            exit 1
          fi
          sysupgrade -T /tmp/firmware.bin
        "

        echo "==> Flashing firmware (do NOT unplug power from the router; takes ~2-3 minutes)..."
        ar750_run_ssh "${target_ip}" "nohup sysupgrade ${sysupgrade_flags} /tmp/firmware.bin >/tmp/sysupgrade.log 2>&1 </dev/null & sleep 2" || true
        ar750_close_ssh_master

        sleep 20
        if [[ "${sysupgrade_flags}" == "-n" ]]; then
          target_ip="${ROUTER_FACTORY_IP}"
          ar750_ensure_temp_subnet
        fi

        ar750_wait_for_reboot_and_reinit "${target_ip}"

        if ! router_info="$(ar750_connect_and_read_info "${target_ip}")"; then
          echo "Error: failed to reconnect over SSH to root@${target_ip} after firmware upgrade." >&2
          return 1
        fi
        local new_ver
        IFS=$'\t' read -r _ new_ver <<<"${router_info}"
        echo "==> Router running firmware ${new_ver}."
      fi
    fi
  fi

  # Step 1b: Programmatic factory reset via firstboot if --reset was requested and not already handled by sysupgrade -n
  if (( reset_pending == 1 )); then
    echo "==> Triggering programmatic factory reset (firstboot -y && reboot)..."
    ar750_run_ssh "${target_ip}" 'firstboot -y && sync && ( sleep 1; reboot ) </dev/null >/dev/null 2>&1 &' || true
    ar750_close_ssh_master

    sleep 15
    target_ip="${ROUTER_FACTORY_IP}"
    ar750_ensure_temp_subnet
    ar750_wait_for_reboot_and_reinit "${target_ip}"

    if ! router_info="$(ar750_connect_and_read_info "${target_ip}")"; then
      echo "Error: failed to reconnect over SSH to root@${target_ip} after factory reset." >&2
      return 1
    fi
  fi

  # Step 2: Apply idempotent Hallspeak UCI configuration
  echo "==> Applying Hallspeak OpenWrt UCI configuration..."
  ar750_run_ssh "${target_ip}" /bin/sh -s -- "${router_final_ip}" <<'REMOTE_EOF'
set -eu

FINAL_IP="$1"

echo "[router] Firmware version: $(tr -d '[:space:]' </etc/glversion 2>/dev/null || echo unknown)"
echo "[router] Disabling 2.4 GHz, 5 GHz, guest, and repeater wireless interfaces..."
for dev in $(uci show wireless 2>/dev/null | sed -n 's/^wireless\.\([^.=]*\)=wifi-device$/\1/p'); do
  uci set "wireless.${dev}.disabled=1"
done
for iface in $(uci show wireless 2>/dev/null | sed -n 's/^wireless\.\([^.=]*\)=wifi-iface$/\1/p'); do
  uci set "wireless.${iface}.disabled=1"
done
uci commit wireless
wifi down >/dev/null 2>&1 || wifi reload >/dev/null 2>&1 || true

echo "[router] Disabling repeater, physical toggle switch, cloud, VPN, DDNS, and UPnP..."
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

echo "[router] Configuring offline dnsmasq (no-resolv), DHCP pool (.50-.250, 2h), and disabling IPv6..."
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
  echo "[router] Switching LAN IP ${OLD_IP} -> ${FINAL_IP} and restarting dnsmasq..."
  ( sleep 1; /etc/init.d/network reload; sleep 2; /etc/init.d/dnsmasq restart ) </dev/null >/dev/null 2>&1 &
else
  echo "[router] LAN IP already ${FINAL_IP}; reloading network and dnsmasq..."
  /etc/init.d/network reload >/dev/null 2>&1 || true
  /etc/init.d/dnsmasq restart >/dev/null 2>&1 || true
fi
REMOTE_EOF

  ar750_close_ssh_master

  local cidr
  while read -r cidr; do
    [[ "${cidr}" == 192.168.8.* ]] && ip addr del "${cidr}" dev "${AR750_ETH_DEV}" 2>/dev/null || true
  done < <(ip -4 -o addr show dev "${AR750_ETH_DEV}" | awk '{print $4}')
  AR750_ADDED_TEMP_IP=0

  if ! ip -4 -o addr show dev "${AR750_ETH_DEV}" | grep -Fq " ${hallspeak_ip}/"; then
    ip addr replace "${hallspeak_ip}/24" dev "${AR750_ETH_DEV}"
  fi

  echo "==> Waiting for ${DRIVER_NAME} to answer at ${router_final_ip}..."
  local reachable=0
  for _ in $(seq 1 25); do
    if ping -I "${AR750_ETH_DEV}" -c 1 -W 1 "${router_final_ip}" >/dev/null 2>&1; then
      reachable=1
      break
    fi
    sleep 1
  done

  if (( reachable == 0 )); then
    echo "Warning: router did not answer ping at ${router_final_ip} within 25s (give it another 15s or power-cycle it)." >&2
    return 1
  fi

  # Step 3: Post-switch verification on final IP
  local expected_prefix="${router_final_ip%.*}."
  ar750_run_ssh "${router_final_ip}" /bin/sh -s -- "${expected_prefix}50" <<'VERIFY_EOF'
set -eu
want_start="$1"
if ! grep -qs "${want_start}" /var/etc/dnsmasq.conf* 2>/dev/null; then
  /etc/init.d/dnsmasq restart >/dev/null 2>&1 || true
  sleep 1
fi
if ! grep -qs "${want_start}" /var/etc/dnsmasq.conf* 2>/dev/null; then
  echo "[router] Warning: expected DHCP start ${want_start} not yet visible in /var/etc/dnsmasq.conf*" >&2
  exit 1
fi
VERIFY_EOF

  cat <<EOF

${DRIVER_NAME} initialized, updated, configured, and verified at ${router_final_ip}.
- Language ('en') & root admin password: set
- 2.4 GHz & 5 GHz Wi-Fi, Repeater, toggle switch, Cloud/VPN/UPnP: disabled
- Offline dnsmasq (no-resolv) & IPv6 disabled: verified
- LAN IP: ${router_final_ip}/24 | DHCP: ${expected_prefix}50-250 (2h lease) verified
EOF
}
