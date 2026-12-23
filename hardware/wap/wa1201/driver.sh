#!/usr/bin/env bash
# Hardware driver for TP-Link TL-WA1201 wireless access point:
#   1. Completes first-boot admin password setup via HTTP API (LuCI v2 or MERProxy v3) if factory-fresh
#   2. Optionally factory-resets NVRAM via HTTP API when --reset is passed
#   3. Checks/caches matching official TP-Link firmware via laptop Wi-Fi (or flashes --fw FILE.bin/.zip)
#   4. Configures Access Point mode, 5 GHz WPA2-PSK/AES on non-DFS channel, disables 2.4 GHz/WPS/Portal/DHCP,
#      switches LAN to static 10.10.10.2/24 (gateway 10.10.10.1), and verifies settings over HTTP

WA1201_DRIVER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WA1201_API_PY="${WA1201_DRIVER_DIR}/wa1201_api.py"

wap_wa1201_detect_eth() {
  local dev
  dev="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
  if [[ -z "${dev}" ]]; then
    dev="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
  fi
  printf '%s\n' "${dev}"
}

wap_wa1201_probe_api() {
  local eth_dev="$1" ip="$2" out=""
  if out="$(python3 "${WA1201_API_PY}" probe --host "${ip}" --interface "${eth_dev}" 2>/dev/null)"; then
    printf '%s' "${out}" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    if d.get("reachable"):
        print(f"{d.get(\"protocol\",\"api\")}:{d.get(\"state\",\"unknown\")}")
except Exception:
    pass
'
    return 0
  fi
  printf 'unknown\n'
}

# Emits: STATUS<TAB>NAME<TAB>DETAIL<TAB>FIXABLE
driver_wap_check() {
  local wap_final_ip="${WAP_FINAL_IP:-10.10.10.2}"
  local eth_dev
  eth_dev="$(wap_wa1201_detect_eth)"
  if [[ -z "${eth_dev}" ]]; then
    printf 'FAIL\tEthernet interface\tNo wired Ethernet port detected on laptop\t0\n'
    return 0
  fi

  local carrier="0"
  [[ -r "/sys/class/net/${eth_dev}/carrier" ]] && carrier="$(cat "/sys/class/net/${eth_dev}/carrier" 2>/dev/null || echo 0)"

  if [[ "${carrier}" == "1" ]] && ping -I "${eth_dev}" -c 1 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
    printf 'OK\tWAP static IP\tReachable at %s on %s\t0\n' "${wap_final_ip}" "${eth_dev}"
    local api_state
    api_state="$(wap_wa1201_probe_api "${eth_dev}" "${wap_final_ip}")"
    if [[ "${api_state}" == *:initialized ]]; then
      printf 'OK\tAdmin initialization\tInitialized (%s) at http://%s\t0\n' "${api_state%%:*}" "${wap_final_ip}"
    elif [[ "${api_state}" == *:uninitialized ]]; then
      printf 'FAIL\tAdmin initialization\tUninitialized (%s) at %s (run WAP setup)\t1\n' "${api_state%%:*}" "${wap_final_ip}"
    elif curl --interface "${eth_dev}" -sI --max-time 2 "http://${wap_final_ip}" >/dev/null 2>&1; then
      printf 'OK\tWAP management UI\tHTTP listening at http://%s\t0\n' "${wap_final_ip}"
    else
      printf 'WARN\tWAP management UI\tPing succeeded at %s, but HTTP :80 did not respond\t0\n' "${wap_final_ip}"
    fi
  else
    local found_factory=0 factory_state="unknown"
    if [[ "${EUID}" -eq 0 && "${carrier}" == "1" ]]; then
      local had_temp=0
      if ip -4 -o addr show dev "${eth_dev}" | grep -q ' 192\.168\.0\.'; then
        had_temp=1
      else
        ip addr replace "${WAP_FACTORY_SETUP_CIDR}" dev "${eth_dev}" 2>/dev/null || true
      fi
      if ping -I "${eth_dev}" -c 1 -W 1 "${WAP_FACTORY_IP}" >/dev/null 2>&1; then
        found_factory=1
        factory_state="$(wap_wa1201_probe_api "${eth_dev}" "${WAP_FACTORY_IP}")"
      fi
      if (( had_temp == 0 )); then
        ip addr del "${WAP_FACTORY_SETUP_CIDR}" dev "${eth_dev}" 2>/dev/null || true
      fi
    fi

    if (( found_factory == 1 )); then
      printf 'FAIL\tWAP configuration\tFactory %s detected at %s (%s); ready for headless setup -> %s\t1\n' \
        "${DRIVER_NAME}" "${WAP_FACTORY_IP}" "${factory_state}" "${wap_final_ip}"
    elif [[ "${carrier}" != "1" ]]; then
      printf 'WARN\tWAP reachability\tEthernet cable unplugged on %s (cannot probe %s)\t0\n' "${eth_dev}" "${wap_final_ip}"
    else
      printf 'WARN\tWAP reachability\tNo reply at %s or factory %s on %s (check 12V power & Port 3)\t0\n' \
        "${wap_final_ip}" "${WAP_FACTORY_IP}" "${eth_dev}"
    fi
  fi

  # Over-the-air 5 GHz band/channel & factory SSID check if laptop Wi-Fi is enabled
  if command -v nmcli >/dev/null 2>&1 && [[ "$(nmcli radio wifi 2>/dev/null || true)" == "enabled" ]]; then
    local wifi_scan
    wifi_scan="$(nmcli -t -f SSID,CHAN,FREQ,SECURITY dev wifi list --rescan no 2>/dev/null || true)"
    if grep -qiE '^TP-Link_' <<<"${wifi_scan}"; then
      printf 'FAIL\tWAP factory SSID\tDefault TP-Link_* SSID is broadcasting on air (run WAP setup)\t1\n'
    fi
    if grep -q '^Hallspeak-Audio:' <<<"${wifi_scan}"; then
      local bad_24=0 bad_dfs=0 good_5=0 chan freq
      while IFS=: read -r _ chan freq _; do
        if [[ "${freq}" == 2* ]]; then
          bad_24=1
        elif [[ "${chan}" =~ ^[0-9]+$ ]]; then
          if (( chan >= 52 && chan <= 144 )); then
            bad_dfs=1
          else
            good_5=1
          fi
        fi
      done < <(grep '^Hallspeak-Audio:' <<<"${wifi_scan}")

      if (( bad_24 == 1 )); then
        printf 'FAIL\tWAP 2.4 GHz radio\tHallspeak-Audio is broadcasting on 2.4 GHz (disable 2.4 GHz on WAP)\t1\n'
      fi
      if (( bad_dfs == 1 )); then
        printf 'FAIL\tWAP 5 GHz channel\tHallspeak-Audio is on a DFS channel 52-144 (move to 36/40/44/48)\t1\n'
      elif (( good_5 == 1 )); then
        printf 'OK\tWAP 5 GHz broadcast\tHallspeak-Audio visible on non-DFS 5 GHz channel\t0\n'
      fi
    fi
  fi
}

driver_wap_configure() {
  local wap_final_ip="${WAP_FINAL_IP:-10.10.10.2}"
  local router_ip="${ROUTER_FINAL_IP:-10.10.10.1}"
  local hallspeak_ip="${HALLSPEAK_IP:-10.10.10.10}"
  local cache_dir="/var/cache/hallspeak/wa1201"

  WA1201_CURRENT_PASS="${WAP_CURRENT_PASSWORD:-${WA1201_CURRENT_PASSWORD:-${WAP_PASSWORD:-${WA1201_PASSWORD:-}}}}"
  WA1201_NEW_PASS="${WAP_PASSWORD:-${WA1201_PASSWORD:-}}"
  WA1201_WIFI_PASS="${WAP_WIFI_PASSWORD:-${WA1201_WIFI_PASSWORD:-}}"

  local do_reset=0 skip_update=0 finish_mode=0 browser_mode=0
  local custom_fw="" explicit_ip=""
  local ssid="Hallspeak-Audio" channel="36" htmode="40" txpower="high" isolate=1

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
        custom_fw="${2:?--fw requires a .bin or .zip file path}"
        shift 2
        ;;
      --ssid)
        ssid="${2:?--ssid requires an SSID value}"
        shift 2
        ;;
      --channel)
        channel="${2:?--channel requires a 5 GHz channel number}"
        shift 2
        ;;
      --htmode)
        htmode="${2:?--htmode requires 20, 40, or 80}"
        shift 2
        ;;
      --txpower)
        txpower="${2:?--txpower requires high, middle, or low}"
        shift 2
        ;;
      --ip)
        wap_final_ip="${2:?--ip requires an IPv4 address}"
        shift 2
        ;;
      --no-isolation)
        isolate=0
        shift
        ;;
      --done|--finish)
        finish_mode=1
        shift
        ;;
      --browser|--interactive)
        browser_mode=1
        shift
        ;;
      -*)
        echo "Unknown WAP driver option: $1 (try --help)" >&2
        return 1
        ;;
      *)
        explicit_ip="$1"
        shift
        ;;
    esac
  done

  local bin
  for bin in python3 ip ping curl; do
    if ! command -v "${bin}" >/dev/null 2>&1; then
      echo "Error: required command '${bin}' is not installed." >&2
      return 1
    fi
  done

  if [[ ! -f "${WA1201_API_PY}" ]]; then
    echo "Error: WA1201 API helper missing at ${WA1201_API_PY}" >&2
    return 1
  fi

  case "${channel}" in
    36|40|44|48|149|153|157|161|165) ;;
    *)
      echo "Error: --channel ${channel} is not a valid non-DFS 5 GHz channel (allowed: 36, 40, 44, 48, 149, 153, 157, 161, 165)." >&2
      return 1
      ;;
  esac

  case "${htmode}" in
    20|40|80) ;;
    *)
      echo "Error: --htmode ${htmode} must be 20, 40, or 80." >&2
      return 1
      ;;
  esac

  case "${txpower}" in
    high|middle|medium|low) ;;
    *)
      echo "Error: --txpower ${txpower} must be high, middle, or low." >&2
      return 1
      ;;
  esac

  if [[ -n "${custom_fw}" && ! -f "${custom_fw}" ]]; then
    echo "Error: firmware file not found: ${custom_fw}" >&2
    return 1
  fi

  WA1201_ETH_DEV="$(wap_wa1201_detect_eth)"
  if [[ -z "${WA1201_ETH_DEV}" ]]; then
    echo "Error: could not detect a wired Ethernet interface on this laptop." >&2
    return 1
  fi

  wa1201_strip_all_temp_ips() {
    local cidr
    while read -r cidr; do
      [[ -z "${cidr}" || "${cidr}" == "${hallspeak_ip}/24" ]] && continue
      ip addr del "${cidr}" dev "${WA1201_ETH_DEV}" 2>/dev/null || true
    done < <(ip -4 -o addr show dev "${WA1201_ETH_DEV}" | awk '{print $4}')
    if nmcli -t -f NAME connection show 2>/dev/null | grep -Fxq hallspeak-lan; then
      nmcli connection up hallspeak-lan >/dev/null 2>&1 || true
    fi
  }

  if (( finish_mode == 1 )); then
    wa1201_strip_all_temp_ips
    echo "==> Removed temporary WAP setup IP on ${WA1201_ETH_DEV}."
    if ping -I "${WA1201_ETH_DEV}" -c 2 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
      echo "==> Verified WAP reachable at ${wap_final_ip}."
    else
      echo "Note: ${wap_final_ip} did not reply yet (verify WAP reboot completed and cable is connected)." >&2
    fi
    return 0
  fi

  if (( browser_mode == 1 )); then
    ip link set "${WA1201_ETH_DEV}" up
    ip addr replace "${WAP_FACTORY_SETUP_CIDR}" dev "${WA1201_ETH_DEV}"
    echo "==> Added temporary setup address ${WAP_FACTORY_SETUP_CIDR} on ${WA1201_ETH_DEV}."
    local manual_url="http://${WAP_FACTORY_IP}"
    if ping -I "${WA1201_ETH_DEV}" -c 1 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
      manual_url="http://${wap_final_ip}"
    fi
    echo "Open ${manual_url} in a browser, configure Static IP ${wap_final_ip}, then run: sudo ./configure-wap.sh --done"
    return 0
  fi

  ip link set "${WA1201_ETH_DEV}" up
  WA1201_ADDED_TEMP_IP=0
  WA1201_TMP_DIR="$(mktemp -d /tmp/wa1201-fw.XXXXXX)"

  wa1201_ensure_temp_subnet() {
    if ! ip -4 -o addr show dev "${WA1201_ETH_DEV}" | grep -q ' 192\.168\.0\.'; then
      ip addr replace "${WAP_FACTORY_SETUP_CIDR}" dev "${WA1201_ETH_DEV}"
      WA1201_ADDED_TEMP_IP=1
    fi
  }

  wa1201_cleanup_temp_ip() {
    if (( WA1201_ADDED_TEMP_IP == 1 )); then
      ip addr del "${WAP_FACTORY_SETUP_CIDR}" dev "${WA1201_ETH_DEV}" 2>/dev/null || true
      WA1201_ADDED_TEMP_IP=0
    fi
  }

  wa1201_cleanup_on_exit() {
    wa1201_cleanup_temp_ip
    rm -rf "${WA1201_TMP_DIR}"
  }
  trap wa1201_cleanup_on_exit EXIT

  wa1201_prompt_new_admin_password() {
    local allow_keep="${1:-0}"
    if [[ -n "${WA1201_NEW_PASS}" ]] && (( ${#WA1201_NEW_PASS} >= 8 && ${#WA1201_NEW_PASS} <= 32 )); then
      return 0
    fi
    local p1="" p2=""
    while true; do
      if (( allow_keep == 1 && ${#WA1201_CURRENT_PASS} >= 6 && ${#WA1201_CURRENT_PASS} <= 32 )); then
        read -r -s -p "Choose new WAP admin password after reset (8-32 chars, or Enter to keep current): " p1
        echo >&2
        if [[ -z "${p1}" ]]; then
          WA1201_NEW_PASS="${WA1201_CURRENT_PASS}"
          return 0
        fi
      else
        read -r -s -p "Choose new WAP admin password (8-32 ASCII characters): " p1
        echo >&2
      fi
      if (( ${#p1} < 8 || ${#p1} > 32 )); then
        echo "Admin password must be between 8 and 32 characters." >&2
        continue
      fi
      read -r -s -p "Confirm new WAP admin password: " p2
      echo >&2
      if [[ "${p1}" != "${p2}" ]]; then
        echo "Passwords did not match; try again." >&2
        continue
      fi
      WA1201_NEW_PASS="${p1}"
      return 0
    done
  }

  wa1201_prompt_existing_admin_password() {
    local host="$1"
    [[ -n "${WA1201_CURRENT_PASS}" ]] && return 0
    read -r -s -p "Enter current WAP admin password for http://${host}: " WA1201_CURRENT_PASS
    echo >&2
  }

  wa1201_prompt_wifi_password() {
    local existing_psk="${1:-}"
    if [[ -n "${WA1201_WIFI_PASS}" ]] && (( ${#WA1201_WIFI_PASS} >= 8 && ${#WA1201_WIFI_PASS} <= 63 )); then
      return 0
    fi
    local p1="" p2=""
    while true; do
      if [[ -n "${existing_psk}" ]] && (( ${#existing_psk} >= 8 && ${#existing_psk} <= 63 && do_reset == 0 )); then
        read -r -s -p "Enter WPA2 password for '${ssid}' (8-63 chars, or Enter to keep existing): " p1
        echo >&2
        if [[ -z "${p1}" ]]; then
          WA1201_WIFI_PASS="${existing_psk}"
          return 0
        fi
      else
        read -r -s -p "Choose WPA2 password for '${ssid}' Wi-Fi (8-63 ASCII characters): " p1
        echo >&2
      fi
      if (( ${#p1} < 8 || ${#p1} > 63 )); then
        echo "Wi-Fi password must be between 8 and 63 characters." >&2
        continue
      fi
      read -r -s -p "Confirm WPA2 password for '${ssid}': " p2
      echo >&2
      if [[ "${p1}" != "${p2}" ]]; then
        echo "Passwords did not match; try again." >&2
        continue
      fi
      WA1201_WIFI_PASS="${p1}"
      return 0
    done
  }

  wa1201_wait_for_api() {
    local ip="$1" max_tries="${2:-30}" state="unknown"
    for _ in $(seq 1 "${max_tries}"); do
      state="$(wap_wa1201_probe_api "${WA1201_ETH_DEV}" "${ip}")"
      if [[ "${state}" != "unknown" && -n "${state}" ]]; then
        printf '%s\n' "${state}"
        return 0
      fi
      sleep 2
    done
    printf 'unknown\n'
  }

  wa1201_complete_oobe() {
    local ip="$1" proto_state="$2"
    echo "==> WAP at ${ip} is factory-fresh (${proto_state}); setting initial admin password via HTTP API..."
    wa1201_prompt_new_admin_password 0
    WAP_ADMIN_PASS="${WA1201_NEW_PASS}" \
      python3 "${WA1201_API_PY}" init --host "${ip}" --interface "${WA1201_ETH_DEV}" >/dev/null
    WA1201_CURRENT_PASS="${WA1201_NEW_PASS}"
    sleep 2
  }

  wa1201_wait_reboot_and_reacquire() {
    local preferred_ip="$1" fallback_ip="$2" found_ip=""
    echo "==> Waiting for ${DRIVER_NAME} to boot back up..."
    for _ in $(seq 1 90); do
      if ping -I "${WA1201_ETH_DEV}" -c 1 -W 1 "${preferred_ip}" >/dev/null 2>&1; then
        found_ip="${preferred_ip}"
        break
      fi
      if [[ -n "${fallback_ip}" && "${fallback_ip}" != "${preferred_ip}" ]] \
        && ping -I "${WA1201_ETH_DEV}" -c 1 -W 1 "${fallback_ip}" >/dev/null 2>&1; then
        found_ip="${fallback_ip}"
        break
      fi
      sleep 2
    done

    if [[ -z "${found_ip}" ]]; then
      echo "Error: WAP did not respond at ${preferred_ip}${fallback_ip:+ or ${fallback_ip}} within 3 minutes." >&2
      return 1
    fi

    local post_state
    post_state="$(wa1201_wait_for_api "${found_ip}" 35)"
    if [[ "${post_state}" == "unknown" ]]; then
      echo "Error: WAP answered ping at ${found_ip}, but HTTP management API did not come ready." >&2
      return 1
    fi
    if [[ "${post_state}" == *:uninitialized ]]; then
      wa1201_complete_oobe "${found_ip}" "${post_state}"
    fi
    WA1201_ACTIVE_IP="${found_ip}"
  }

  local target_ip=""
  if [[ -n "${explicit_ip}" ]]; then
    target_ip="${explicit_ip}"
    [[ "${target_ip}" == 192.168.0.* ]] && wa1201_ensure_temp_subnet
  else
    echo "==> Probing for ${DRIVER_NAME} on ${WA1201_ETH_DEV}..."
    if ping -I "${WA1201_ETH_DEV}" -c 1 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
      target_ip="${wap_final_ip}"
      echo "Found WAP on kit IP: ${target_ip}"
    else
      wa1201_ensure_temp_subnet
      if ping -I "${WA1201_ETH_DEV}" -c 2 -W 1 "${WAP_FACTORY_IP}" >/dev/null 2>&1; then
        target_ip="${WAP_FACTORY_IP}"
        echo "Found factory-default WAP at: ${target_ip}"
      else
        echo "Error: no response from ${wap_final_ip} or ${WAP_FACTORY_IP} on ${WA1201_ETH_DEV}." >&2
        echo "Check that ${DRIVER_NAME} is powered (${WAP_POWER_SPEC}), booted (~45s), and plugged into its ${WAP_LAN_PORT_LABEL} port." >&2
        echo "Note: if a router DHCP server was attached when a factory WAP booted, disconnect the router or hold Reset (~8s) so it falls back to ${WAP_FACTORY_IP}." >&2
        return 1
      fi
    fi
  fi

  local started_uninitialized=0 api_state
  api_state="$(wa1201_wait_for_api "${target_ip}" 25)"
  if [[ "${api_state}" == "unknown" ]]; then
    echo "Error: ${target_ip} answered ping, but no supported ${DRIVER_NAME} HTTP API responded." >&2
    return 1
  fi

  if [[ "${api_state}" == *:uninitialized ]]; then
    started_uninitialized=1
    if (( do_reset == 1 )); then
      echo "==> WAP is already in factory-fresh state; skipping redundant reset."
    fi
    wa1201_complete_oobe "${target_ip}" "${api_state}"
  else
    wa1201_prompt_existing_admin_password "${target_ip}"
    if (( do_reset == 1 )); then
      wa1201_prompt_new_admin_password 1
    elif [[ -z "${WA1201_NEW_PASS}" ]]; then
      WA1201_NEW_PASS="${WA1201_CURRENT_PASS}"
    fi
  fi

  echo "==> Authenticating to ${DRIVER_NAME} HTTP API at ${target_ip}..."
  local info_json=""
  if ! info_json="$(WAP_ADMIN_PASS="${WA1201_CURRENT_PASS}" python3 "${WA1201_API_PY}" info --host "${target_ip}" --interface "${WA1201_ETH_DEV}")"; then
    echo "Error: authentication to http://${target_ip} failed (wrong admin password or session temporarily locked)." >&2
    echo "If locked out, hold the rear Reset pinhole for ~8 seconds while powered on, wait ~60s, and re-run." >&2
    return 1
  fi

  # Step 1: Optional programmatic factory reset (--reset)
  if (( do_reset == 1 && started_uninitialized == 0 )); then
    echo "==> Triggering programmatic factory reset on ${target_ip}..."
    WAP_ADMIN_PASS="${WA1201_CURRENT_PASS}" \
      python3 "${WA1201_API_PY}" reset --host "${target_ip}" --interface "${WA1201_ETH_DEV}" >/dev/null
    sleep 15
    wa1201_ensure_temp_subnet
    WA1201_ACTIVE_IP=""
    wa1201_wait_reboot_and_reacquire "${WAP_FACTORY_IP}" ""
    target_ip="${WA1201_ACTIVE_IP}"
    info_json="$(WAP_ADMIN_PASS="${WA1201_CURRENT_PASS}" python3 "${WA1201_API_PY}" info --host "${target_ip}" --interface "${WA1201_ETH_DEV}")"
  fi

  local proto hw_ver fw_ver hw_major region build_date existing_psk
  IFS=$'\t' read -r proto hw_ver fw_ver hw_major region build_date existing_psk < <(
    printf '%s' "${info_json}" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("\t".join([
    str(d.get("protocol", "")),
    str(d.get("hardware_version", "unknown")),
    str(d.get("firmware_version", "unknown")),
    str(d.get("hw_major", "")),
    str(d.get("region", "")),
    str(d.get("build_date", "")),
    str(d.get("psk_key_5g", "")),
]))
'
  )
  echo "==> Connected (${proto}): hardware='${hw_ver}'${region:+ [${region}]}, firmware='${fw_ver}'"

  # Step 2: Optional firmware upgrade (--fw FILE or automatic online check)
  if (( skip_update == 0 )); then
    local fw_bin_to_flash="" fw_target_label=""
    if [[ -n "${custom_fw}" ]]; then
      local ext_json
      ext_json="$(python3 "${WA1201_API_PY}" extract-fw --input "${custom_fw}" --out-dir "${WA1201_TMP_DIR}")"
      fw_bin_to_flash="$(printf '%s' "${ext_json}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["bin_path"])')"
      fw_target_label="$(basename "${fw_bin_to_flash}")"
    else
      mkdir -p "${cache_dir}"
      local fetch_json fetch_status fetch_reason
      fetch_json="$(python3 "${WA1201_API_PY}" fetch-firmware \
        --hw-major "${hw_major}" \
        --region "${region}" \
        --protocol "${proto}" \
        --current-build "${build_date}" \
        --cache-dir "${cache_dir}")"
      IFS=$'\t' read -r fetch_status fw_bin_to_flash fw_target_label fetch_reason < <(
        printf '%s' "${fetch_json}" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("\t".join([
    str(d.get("status", "")),
    str(d.get("bin_path", "")),
    str(d.get("build_date", "")),
    str(d.get("reason", "")),
]))
'
      )
      case "${fetch_status}" in
        up_to_date)
          echo "==> Firmware is already up to date (build ${build_date})."
          fw_bin_to_flash=""
          ;;
        ready)
          echo "==> Newer ${DRIVER_NAME} firmware available: build ${build_date:-unknown} -> ${fw_target_label}"
          ;;
        offline)
          echo "==> ${fetch_reason}; continuing without firmware upgrade."
          fw_bin_to_flash=""
          ;;
        unsupported|*)
          echo "==> Skipping automatic firmware lookup (${fetch_reason}); pass --fw FILE.bin/.zip to flash manually."
          fw_bin_to_flash=""
          ;;
      esac
    fi

    if [[ -n "${fw_bin_to_flash}" ]]; then
      echo "==> Uploading and flashing firmware (${fw_target_label}; do NOT unplug 12V power, takes ~2-3 minutes)..."
      WAP_ADMIN_PASS="${WA1201_CURRENT_PASS}" python3 "${WA1201_API_PY}" flash \
        --host "${target_ip}" \
        --interface "${WA1201_ETH_DEV}" \
        --file "${fw_bin_to_flash}" \
        --hw-major "${hw_major}" >/dev/null
      sleep 25
      wa1201_ensure_temp_subnet
      WA1201_ACTIVE_IP=""
      wa1201_wait_reboot_and_reacquire "${target_ip}" "${WAP_FACTORY_IP}"
      target_ip="${WA1201_ACTIVE_IP}"
      info_json="$(WAP_ADMIN_PASS="${WA1201_CURRENT_PASS}" python3 "${WA1201_API_PY}" info --host "${target_ip}" --interface "${WA1201_ETH_DEV}")"
      fw_ver="$(printf '%s' "${info_json}" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("firmware_version","unknown"))')"
      echo "==> WAP running firmware: ${fw_ver}"
    fi
  fi

  # Step 3: Prompt for Hall Wi-Fi WPA2 passphrase (if not already supplied)
  wa1201_prompt_wifi_password "${existing_psk}"

  # Step 4: Apply idempotent Hallspeak Access Point configuration
  echo "==> Applying Hallspeak Access Point configuration on ${target_ip}..."
  local cfg_json mode_switched
  cfg_json="$(
    WAP_ADMIN_PASS="${WA1201_CURRENT_PASS}" WAP_WIFI_PASS="${WA1201_WIFI_PASS}" \
      python3 "${WA1201_API_PY}" configure \
        --host "${target_ip}" \
        --interface "${WA1201_ETH_DEV}" \
        --ssid "${ssid}" \
        --channel "${channel}" \
        --htmode "${htmode}" \
        --txpower "${txpower}" \
        --isolate "${isolate}" \
        --lan-ip "${wap_final_ip}" \
        --lan-mask "255.255.255.0" \
        --lan-gw "${router_ip}"
  )"
  mode_switched="$(printf '%s' "${cfg_json}" | python3 -c 'import json,sys; print("1" if json.load(sys.stdin).get("mode_switched") else "0")')"

  if (( mode_switched == 1 )); then
    echo "==> Switched Operation Mode to Access Point; waiting for WAP to reload..."
    sleep 12
    wa1201_ensure_temp_subnet
    WA1201_ACTIVE_IP=""
    wa1201_wait_reboot_and_reacquire "${target_ip}" "${WAP_FACTORY_IP}"
    target_ip="${WA1201_ACTIVE_IP}"
    echo "==> Applying wireless, isolation, DHCP, and static IP settings on ${target_ip}..."
    WAP_ADMIN_PASS="${WA1201_CURRENT_PASS}" WAP_WIFI_PASS="${WA1201_WIFI_PASS}" \
      python3 "${WA1201_API_PY}" configure \
        --host "${target_ip}" \
        --interface "${WA1201_ETH_DEV}" \
        --ssid "${ssid}" \
        --channel "${channel}" \
        --htmode "${htmode}" \
        --txpower "${txpower}" \
        --isolate "${isolate}" \
        --lan-ip "${wap_final_ip}" \
        --lan-mask "255.255.255.0" \
        --lan-gw "${router_ip}" >/dev/null
  fi

  # Step 5: Remove temporary 192.168.0.x setup IP, ensure 10.10.10.10/24 on laptop, and verify on final IP
  local cidr
  while read -r cidr; do
    [[ "${cidr}" == 192.168.0.* ]] && ip addr del "${cidr}" dev "${WA1201_ETH_DEV}" 2>/dev/null || true
  done < <(ip -4 -o addr show dev "${WA1201_ETH_DEV}" | awk '{print $4}')
  WA1201_ADDED_TEMP_IP=0

  if ! ip -4 -o addr show dev "${WA1201_ETH_DEV}" | grep -Fq " ${hallspeak_ip}/"; then
    ip addr replace "${hallspeak_ip}/24" dev "${WA1201_ETH_DEV}"
  fi

  echo "==> Waiting for ${DRIVER_NAME} to answer at ${wap_final_ip}..."
  local reachable=0
  for _ in $(seq 1 45); do
    if ping -I "${WA1201_ETH_DEV}" -c 1 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
      reachable=1
      break
    fi
    sleep 1
  done

  if (( reachable == 0 )); then
    echo "Warning: WAP did not answer ping at ${wap_final_ip} within 45s (give it another 20s or power-cycle it)." >&2
    return 1
  fi

  local api_up
  api_up="$(wa1201_wait_for_api "${wap_final_ip}" 20)"
  if [[ "${api_up}" == "unknown" ]]; then
    echo "Warning: WAP answered ping at ${wap_final_ip}, but HTTP API did not respond in time." >&2
    return 1
  fi

  echo "==> Verifying applied settings via HTTP API at ${wap_final_ip}..."
  WAP_ADMIN_PASS="${WA1201_CURRENT_PASS}" python3 "${WA1201_API_PY}" verify \
    --host "${wap_final_ip}" \
    --interface "${WA1201_ETH_DEV}" \
    --expected-ssid "${ssid}" \
    --expected-channel "${channel}" \
    --expected-htmode "${htmode}" \
    --expected-isolate "${isolate}" \
    --expected-ip "${wap_final_ip}" >/dev/null

  local iso_label="enabled"
  (( isolate == 0 )) && iso_label="disabled"

  cat <<EOF

${DRIVER_NAME} initialized, configured, and verified at ${wap_final_ip}.
- Operation Mode: Access Point (internal DHCP server, WPS, Captive Portal, Guest Wi-Fi: disabled)
- 2.4 GHz Radio: disabled
- 5 GHz Radio: '${ssid}' | WPA2-PSK/AES | Channel ${channel} (${htmode} MHz) | TX Power: ${txpower}
- Airtime & Isolation: WMM enabled | Short GI enabled | AP Isolation ${iso_label}
- Static LAN IP: ${wap_final_ip}/24 (gateway ${router_ip})
EOF
}
