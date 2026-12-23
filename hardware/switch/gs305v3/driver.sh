#!/usr/bin/env bash
# Hardware driver for Netgear GS305v3 5-port Gigabit unmanaged switch.

# Emits: STATUS<TAB>NAME<TAB>DETAIL<TAB>FIXABLE
driver_switch_check() {
  local eth_dev
  eth_dev="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
  if [[ -z "${eth_dev}" ]]; then
    eth_dev="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
  fi

  if [[ -n "${eth_dev}" && -r "/sys/class/net/${eth_dev}/carrier" ]]; then
    local carrier speed duplex
    carrier="$(cat "/sys/class/net/${eth_dev}/carrier" 2>/dev/null || echo 0)"
    speed="$(cat "/sys/class/net/${eth_dev}/speed" 2>/dev/null || echo unknown)"
    duplex="$(cat "/sys/class/net/${eth_dev}/duplex" 2>/dev/null || echo unknown)"
    if [[ "${carrier}" == "1" ]]; then
      if [[ "${speed}" == "1000" ]]; then
        printf 'OK\tGigabit switch link\t%s active at 1000 Mbps (%s duplex)\t0\n' "${eth_dev}" "${duplex}"
      elif [[ "${speed}" == "100" ]]; then
        printf 'WARN\tSwitch link speed\t%s linked at 100 Mbps (plugged directly into 100M router instead of Gigabit switch, or 2-pair cable)\t0\n' "${eth_dev}"
      else
        printf 'INFO\tSwitch link speed\t%s active (%s Mbps)\t0\n' "${eth_dev}" "${speed}"
      fi
    else
      printf 'WARN\tSwitch link\tNo cable link on %s (connect switch Port 2 to laptop and apply 5V power)\t0\n' "${eth_dev}"
    fi
  fi

  local labels_ok
  labels_ok="$(get_hardware_state_kv SWITCH_LABELS_CONFIRMED)"
  if [[ "${labels_ok}" == "1" ]]; then
    printf 'OK\tPort & power labels\tMarked verified (Ports 1-5 + 5V switch vs 12V WAP cords)\t0\n'
  else
    printf 'WARN\tPort & power labels\tNot marked verified yet (run fix to review & confirm labels)\t1\n'
  fi
}

driver_switch_configure() {
  local confirm_prompt=0
  while (( $# > 0 )); do
    case "$1" in
      --confirm|--interactive)
        confirm_prompt=1
        shift
        ;;
      *)
        shift
        ;;
    esac
  done

  cat <<EOF
==> ${DRIVER_NAME} is an unmanaged Gigabit switch (no software configuration required).

Label the ports and power cord (${SWITCH_POWER_SPEC}):
  Port 1: 1: ROUTER      (to router LAN port)
  Port 2: 2: LAPTOP      (to laptop Ethernet port)
  Port 3: 3: WAP         (to WAP Ethernet port)
  Port 4: 4: BOOTH (OPT) (optional wired interpreter laptop)
  Port 5: 5: WAP 2 (OPT) (optional 2nd WAP at 10.10.10.3)

Power warning: label the ${SWITCH_POWER_SPEC} cord 'SWITCH ONLY (5V)' so it is never confused with a 12V WAP barrel plug.
EOF

  if (( confirm_prompt == 1 )) && [[ -t 0 && "${EUID}" -eq 0 ]]; then
    local ans=""
    echo
    read -r -p "Mark switch port, cable, and 5V power labels as completed? [y/N]: " ans
    if [[ "${ans}" =~ ^[Yy] ]]; then
      set_hardware_state_kv "SWITCH_LABELS_CONFIRMED" "1"
      echo "==> Recorded SWITCH_LABELS_CONFIRMED=1 in ${HARDWARE_STATE_FILE}."
    fi
  fi
}
