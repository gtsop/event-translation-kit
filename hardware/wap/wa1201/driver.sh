#!/usr/bin/env bash
# Hardware driver for TP-Link TL-WA1201 wireless access point.

wap_wa1201_detect_eth() {
  local dev
  dev="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
  if [[ -z "${dev}" ]]; then
    dev="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
  fi
  printf '%s\n' "${dev}"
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
    if curl --interface "${eth_dev}" -sI --max-time 2 "http://${wap_final_ip}" >/dev/null 2>&1; then
      printf 'OK\tWAP management UI\tHTTP listening at http://%s\t0\n' "${wap_final_ip}"
    else
      printf 'WARN\tWAP management UI\tPing succeeded at %s, but HTTP :80 did not respond\t0\n' "${wap_final_ip}"
    fi
  else
    # Probe factory IP 192.168.0.254 safely if running as root and Ethernet cable has carrier
    local found_factory=0
    if [[ "${EUID}" -eq 0 && "${carrier}" == "1" ]]; then
      local had_temp=0
      if ip -4 -o addr show dev "${eth_dev}" | grep -q ' 192\.168\.0\.'; then
        had_temp=1
      else
        ip addr replace "${WAP_FACTORY_SETUP_CIDR}" dev "${eth_dev}" 2>/dev/null || true
      fi
      if ping -I "${eth_dev}" -c 1 -W 1 "${WAP_FACTORY_IP}" >/dev/null 2>&1; then
        found_factory=1
      fi
      if (( had_temp == 0 )); then
        ip addr del "${WAP_FACTORY_SETUP_CIDR}" dev "${eth_dev}" 2>/dev/null || true
      fi
    fi

    if (( found_factory == 1 )); then
      printf 'FAIL\tWAP configuration\tFactory-default %s detected at %s (needs setup -> %s)\t1\n' "${DRIVER_NAME}" "${WAP_FACTORY_IP}" "${wap_final_ip}"
    elif [[ "${carrier}" != "1" ]]; then
      printf 'WARN\tWAP reachability\tEthernet cable unplugged on %s (cannot probe %s)\t0\n' "${eth_dev}" "${wap_final_ip}"
    else
      printf 'WARN\tWAP reachability\tNo reply at %s or factory %s on %s (check 12V power & Port 3)\t1\n' "${wap_final_ip}" "${WAP_FACTORY_IP}" "${eth_dev}"
    fi
  fi

  # Optional over-the-air 5 GHz band/channel check if laptop Wi-Fi is enabled
  if command -v nmcli >/dev/null 2>&1 && [[ "$(nmcli radio wifi 2>/dev/null || true)" == "enabled" ]]; then
    local wifi_scan
    wifi_scan="$(nmcli -t -f SSID,CHAN,FREQ,SECURITY dev wifi list --rescan no 2>/dev/null || true)"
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
  local finish_mode=0 interactive_mode=0

  while (( $# > 0 )); do
    case "$1" in
      --done|--finish|reset|--reset)
        finish_mode=1
        shift
        ;;
      --interactive)
        interactive_mode=1
        shift
        ;;
      -*)
        echo "Unknown WAP driver option: $1 (supported: --done, --interactive)" >&2
        return 1
        ;;
      *)
        shift
        ;;
    esac
  done

  local eth_dev
  eth_dev="$(wap_wa1201_detect_eth)"
  if [[ -z "${eth_dev}" ]]; then
    echo "Error: could not detect a wired Ethernet interface." >&2
    return 1
  fi

  wap_strip_temp_ips() {
    local cidr
    while read -r cidr; do
      [[ -z "${cidr}" || "${cidr}" == "${hallspeak_ip}/24" ]] && continue
      ip addr del "${cidr}" dev "${eth_dev}" 2>/dev/null || true
    done < <(ip -4 -o addr show dev "${eth_dev}" | awk '{print $4}')
    if nmcli -t -f NAME connection show 2>/dev/null | grep -Fxq hallspeak-lan; then
      nmcli connection up hallspeak-lan >/dev/null 2>&1 || true
    fi
  }

  if (( finish_mode == 1 )); then
    wap_strip_temp_ips
    echo "==> Removed temporary WAP setup IP on ${eth_dev}."
    if ping -I "${eth_dev}" -c 2 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
      echo "==> Verified WAP reachable at ${wap_final_ip}."
    else
      echo "Note: ${wap_final_ip} did not reply yet (verify WAP reboot completed and cable is connected)." >&2
    fi
    return 0
  fi

  ip link set "${eth_dev}" up
  ip addr replace "${WAP_FACTORY_SETUP_CIDR}" dev "${eth_dev}"
  echo "==> Added temporary setup address ${WAP_FACTORY_SETUP_CIDR} on ${eth_dev}."

  local target_url="http://${WAP_FACTORY_IP}"
  if ping -I "${eth_dev}" -c 2 -W 1 "${WAP_FACTORY_IP}" >/dev/null 2>&1; then
    echo "==> Reachable: ${DRIVER_NAME} factory UI at ${target_url}"
  elif ping -I "${eth_dev}" -c 2 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
    target_url="http://${wap_final_ip}"
    echo "==> ${DRIVER_NAME} is already on kit IP ${target_url}"
  else
    echo "Note: no ping reply yet from ${WAP_FACTORY_IP} or ${wap_final_ip}. Check 12V power and Ethernet cable." >&2
  fi

  cat <<EOF

Configure ${DRIVER_NAME} in your browser at ${target_url}:
  1. Operation Mode: Access Point
  2. Wireless: disable 2.4 GHz; enable 5 GHz (SSID: Hallspeak-Audio, WPA2-PSK/AES, 40 MHz, channel 36, High power)
  3. Disable WPS and Captive Portal; enable WMM (and AP Isolation if supported by firmware)
  4. Network / LAN (apply last): Static IP ${wap_final_ip}, Mask 255.255.255.0, Gateway ${router_ip}
EOF

  if (( interactive_mode == 1 )) && [[ -t 0 ]]; then
    if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]] && command -v firefox >/dev/null 2>&1; then
      local ans=""
      echo
      read -r -p "Open ${target_url} in Firefox now? [Y/n]: " ans
      if [[ -z "${ans}" || "${ans}" =~ ^[Yy] ]]; then
        sudo -u "${SUDO_USER}" -H env \
          DISPLAY="${DISPLAY:-:0}" \
          XAUTHORITY="${XAUTHORITY:-}" \
          DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u "${SUDO_USER}")/bus}" \
          firefox --new-window "${target_url}" >/dev/null 2>&1 &
      fi
    fi
    echo
    read -r -p "Press Enter once you have saved Static IP ${wap_final_ip} on the WAP (or type 'skip' to keep ${WAP_FACTORY_SETUP_CIDR}): " done_ans
    if [[ "${done_ans}" != "skip" ]]; then
      wap_strip_temp_ips
      echo "==> Cleaned up temporary setup IP; probing ${wap_final_ip}..."
      for _ in $(seq 1 20); do
        if ping -I "${eth_dev}" -c 1 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
          echo "==> Verified ${DRIVER_NAME} reachable at ${wap_final_ip}!"
          return 0
        fi
        sleep 1
      done
      echo "Note: ${wap_final_ip} has not answered ping yet (give it another 15-20s to finish rebooting)." >&2
    fi
    return 0
  fi

  cat <<EOF

When saved, run:
  sudo ./configure-wap.sh --done
EOF
}
