#!/usr/bin/env bash
# OpenWrt SSH ControlMaster, sysupgrade, and UCI helpers for GL-AR750.
set -euo pipefail

CMD="${1:?missing ops subcommand}"
shift

WORK_DIR="$(mktemp -d /tmp/ar750-ops.XXXXXX)"
chmod 700 "${WORK_DIR}"
CTRL_SOCK="${WORK_DIR}/ctrl.sock"
ASKPASS_SCRIPT="${WORK_DIR}/askpass.sh"
ERR_FILE="${WORK_DIR}/ssh.err"

cat >"${ASKPASS_SCRIPT}" <<'EOF'
#!/bin/sh
printf '%s\n' "${AR750_ASKPASS_SECRET:-}"
EOF
chmod 700 "${ASKPASS_SCRIPT}"

cleanup() {
  if [[ -S "${CTRL_SOCK}" ]]; then
    ssh -S "${CTRL_SOCK}" -O exit root@dummy >/dev/null 2>&1 || rm -f "${CTRL_SOCK}"
  fi
  rm -rf "${WORK_DIR}"
}
trap cleanup EXIT INT TERM HUP

SSH_OPTS=(
  -o StrictHostKeyChecking=no
  -o UserKnownHostsFile=/dev/null
  -o LogLevel=ERROR
  -o ConnectTimeout=8
  -o NumberOfPasswordPrompts=1
  -o ControlMaster=auto
  -o "ControlPath=${CTRL_SOCK}"
  -o ControlPersist=60
  -o HostKeyAlgorithms=+ssh-rsa
  -o PubkeyAcceptedAlgorithms=+ssh-rsa
)

run_ssh() {
  local host="$1"
  shift
  AR750_ASKPASS_SECRET="${AR750_PASSWORD:-}" \
    SSH_ASKPASS="${ASKPASS_SCRIPT}" \
    SSH_ASKPASS_REQUIRE=force \
    DISPLAY=ar750:0 \
    ssh "${SSH_OPTS[@]}" "root@${host}" "$@"
}

case "${CMD}" in
  init-rpc-ssh)
    host="${1:?missing host}"
    AR750_ASKPASS_SECRET="" \
      SSH_ASKPASS="${ASKPASS_SCRIPT}" \
      SSH_ASKPASS_REQUIRE=force \
      DISPLAY=ar750:0 \
      ssh "${SSH_OPTS[@]}" -o ControlMaster=no "root@${host}" \
        "curl -fsS http://127.0.0.1/rpc -H 'glinet: 1' -H 'Content-Type: application/json' -d @-" >/dev/null
    ;;

  read-info)
    host="${1:?missing host}"
    auth_failures=0
    for attempt in $(seq 1 10); do
      : >"${ERR_FILE}"
      if out="$(run_ssh "${host}" '
        set -eu
        if [ ! -f /etc/openwrt_release ] || ! command -v uci >/dev/null 2>&1; then
          echo "NOT_OPENWRT"
          exit 1
        fi
        board="$(cat /tmp/sysinfo/board_name 2>/dev/null || awk -F": " "/machine/ {print tolower(\$NF)}" /proc/cpuinfo || true)"
        ver="$(tr -d "[:space:]" </etc/glversion 2>/dev/null || echo "unknown")"
        printf "%s\t%s\n" "${board}" "${ver}"
      ' 2>"${ERR_FILE}")"; then
        printf '%s\n' "${out}"
        exit 0
      fi
      if grep -qi "permission denied" "${ERR_FILE}" 2>/dev/null; then
        auth_failures=$((auth_failures + 1))
        if (( auth_failures >= 2 )); then
          break
        fi
      fi
      (( attempt < 10 )) && sleep 2
    done
    exit 1
    ;;

  flash)
    host="${1:?missing host}"
    fw_file="${2:?missing fw_file}"
    fw_sha256="${3:?missing fw_sha256}"
    clean_flash="${4:-0}"

    run_ssh "${host}" 'wifi down >/dev/null 2>&1 || true; rm -f /tmp/firmware.bin; cat >/tmp/firmware.bin' <"${fw_file}"
    run_ssh "${host}" /bin/sh -s -- "${fw_sha256}" <<'VERIFY_FW_EOF'
set -eu
want_sha="$1"
got_sha="$(sha256sum /tmp/firmware.bin | awk '{print tolower($1)}')"
if [ "${got_sha}" != "${want_sha}" ]; then
  echo "Router SHA-256 mismatch: ${got_sha} != ${want_sha}" >&2
  rm -f /tmp/firmware.bin
  exit 1
fi
sysupgrade -T /tmp/firmware.bin
VERIFY_FW_EOF
    run_ssh "${host}" /bin/sh -s -- "${clean_flash}" <<'RUN_SYSUPGRADE_EOF' || true
clean_flash="$1"
if [ "${clean_flash}" = "1" ]; then
  nohup sysupgrade -n /tmp/firmware.bin >/tmp/sysupgrade.log 2>&1 </dev/null &
else
  nohup sysupgrade /tmp/firmware.bin >/tmp/sysupgrade.log 2>&1 </dev/null &
fi
sleep 2
RUN_SYSUPGRADE_EOF
    ;;

  factory-reset)
    host="${1:?missing host}"
    run_ssh "${host}" 'firstboot -y && sync && ( sleep 1; reboot ) </dev/null >/dev/null 2>&1 &' || true
    ;;

  apply-uci)
    host="${1:?missing host}"
    final_ip="${2:?missing final_ip}"
    run_ssh "${host}" /bin/sh -s -- "${final_ip}" <<'REMOTE_EOF'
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
    ;;

  verify-dnsmasq)
    host="${1:?missing host}"
    want_start="${2:?missing want_start}"
    run_ssh "${host}" /bin/sh -s -- "${want_start}" <<'VERIFY_EOF'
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
    ;;

  *)
    echo "Unknown ar750 ops command: ${CMD}" >&2
    exit 1
    ;;
esac
