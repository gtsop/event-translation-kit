#!/usr/bin/env bash
# Hardware driver for TP-Link TL-WA1201 wireless access point.
# The TL-WA1201 exposes a web UI only (no SSH/CLI), so this driver prepares the laptop
# Ethernet interface on 192.168.0.100/24, verifies reachability, and prints the exact steps
# (or cleans up the temporary subnet with --done).

driver_wap_configure() {
  local wap_final_ip="${WAP_FINAL_IP:-10.10.10.2}"
  local router_ip="${ROUTER_FINAL_IP:-10.10.10.1}"
  local hallspeak_ip="${HALLSPEAK_IP:-10.10.10.10}"
  local finish_mode=0

  while (( $# > 0 )); do
    case "$1" in
      --done|--finish|reset|--reset)
        finish_mode=1
        shift
        ;;
      -*)
        echo "Unknown WAP driver option: $1 (supported: --done)" >&2
        return 1
        ;;
      *)
        shift
        ;;
    esac
  done

  local eth_dev
  eth_dev="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
  if [[ -z "${eth_dev}" ]]; then
    eth_dev="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
  fi
  if [[ -z "${eth_dev}" ]]; then
    echo "Error: could not detect a wired Ethernet interface." >&2
    return 1
  fi

  if (( finish_mode == 1 )); then
    local cidr
    while read -r cidr; do
      [[ -z "${cidr}" || "${cidr}" == "${hallspeak_ip}/24" ]] && continue
      ip addr del "${cidr}" dev "${eth_dev}" 2>/dev/null || true
    done < <(ip -4 -o addr show dev "${eth_dev}" | awk '{print $4}')
    if nmcli -t -f NAME connection show 2>/dev/null | grep -Fxq hallspeak-lan; then
      nmcli connection up hallspeak-lan >/dev/null 2>&1 || true
    fi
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

  if ping -I "${eth_dev}" -c 2 -W 1 "${WAP_FACTORY_IP}" >/dev/null 2>&1; then
    echo "==> Reachable: ${DRIVER_NAME} factory UI at http://${WAP_FACTORY_IP}"
  elif ping -I "${eth_dev}" -c 2 -W 1 "${wap_final_ip}" >/dev/null 2>&1; then
    echo "==> ${DRIVER_NAME} is already on kit IP http://${wap_final_ip}"
  else
    echo "Note: no ping reply yet from ${WAP_FACTORY_IP} or ${wap_final_ip}. Check 12V power and Ethernet cable." >&2
  fi

  cat <<EOF

Configure ${DRIVER_NAME} in your browser at http://${WAP_FACTORY_IP}:
  1. Operation Mode: Access Point
  2. Wireless: disable 2.4 GHz; enable 5 GHz (SSID: Hallspeak-Audio, WPA2-PSK/AES, 40 MHz, channel 36, High power)
  3. Disable WPS and Captive Portal; enable WMM (and AP Isolation if supported by firmware)
  4. Network / LAN (apply last): Static IP ${wap_final_ip}, Mask 255.255.255.0, Gateway ${router_ip}

When saved, run:
  sudo ./configure-wap.sh --done
EOF
}
