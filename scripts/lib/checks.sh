#!/usr/bin/env bash
# Hardware and system compliance checks for laptop, router, WAP, and switch.
# Produces structured JSON (collect_all_checks_json) for the TUI and CLI --check mode.
set -euo pipefail

CHECKS_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/hardware.sh
source "${CHECKS_LIB_DIR}/hardware.sh"

resolve_desktop_user_home() {
  local candidate
  for candidate in \
    "${SUDO_USER:-}" \
    "$(logname 2>/dev/null || true)" \
    "$(awk -F= '/^autologin-user=/{print $2; exit}' /etc/lightdm/lightdm.conf.d/50-hallspeak-autologin.conf 2>/dev/null || true)" \
    "$(getent passwd | awk -F: '$3 >= 1000 && $3 < 60000 {print $1; exit}')"
  do
    if [[ -n "${candidate}" && "${candidate}" != "root" ]] && id "${candidate}" >/dev/null 2>&1; then
      getent passwd "${candidate}" | cut -d: -f6
      return 0
    fi
  done
  return 1
}

# Emits: STATUS<TAB>NAME<TAB>DETAIL<TAB>FIXABLE
check_laptop_role() {
  local app_dir="/opt/hallspeak"
  local hallspeak_ip="${HALLSPEAK_IP:-10.10.10.10}"
  local rtc_start="${RTC_PORT_START:-44400}"
  local rtc_end="${RTC_PORT_END:-44401}"

  # 1. Docker Engine & Compose
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    if systemctl is-active --quiet docker.service 2>/dev/null; then
      printf 'OK\tDocker Engine & Compose\tdocker.service active\t0\n'
    else
      printf 'FAIL\tDocker Engine & Compose\tInstalled, but docker.service is not active\t1\n'
    fi
  else
    printf 'FAIL\tDocker Engine & Compose\tNot installed (auto-fix runs install.sh)\t1\n'
  fi

  # 2. Container images cached
  local ver="0.16.1"
  if [[ -f "${app_dir}/.env" ]]; then
    local env_ver
    env_ver="$(awk -F= '/^HALLSPEAK_VERSION=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${app_dir}/.env" 2>/dev/null || true)"
    [[ -n "${env_ver}" ]] && ver="${env_ver}"
  fi
  if command -v docker >/dev/null 2>&1 \
    && docker image inspect "ghcr.io/simon-vajda/hallspeak:${ver}" >/dev/null 2>&1 \
    && docker image inspect "caddy:2" >/dev/null 2>&1; then
    printf 'OK\tContainer images\thallspeak:%s and caddy:2 cached locally\t0\n' "${ver}"
  else
    printf 'FAIL\tContainer images\thallspeak:%s or caddy:2 missing locally\t1\n' "${ver}"
  fi

  # 3. Static kit configuration in /opt/hallspeak
  if [[ -f "${app_dir}/.env" && -f "${app_dir}/Caddyfile" && -f "${app_dir}/compose.yaml" ]]; then
    local static_flag pub_addr host_bind
    static_flag="$(awk -F= '/^HALLSPEAK_STATIC_CONFIG=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${app_dir}/.env" 2>/dev/null || true)"
    pub_addr="$(awk -F= '/^PUBLIC_ADDRESS=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${app_dir}/.env" 2>/dev/null || true)"
    host_bind="$(awk -F= '/^HOST=/{gsub(/[[:space:]"'\'']/,"",$2); print $2; exit}' "${app_dir}/.env" 2>/dev/null || true)"
    if [[ "${static_flag}" == "1" && "${pub_addr}" == "${hallspeak_ip}" && "${host_bind}" == "127.0.0.1" ]] \
      && grep -Fq "https://${hallspeak_ip}" "${app_dir}/Caddyfile" 2>/dev/null; then
      printf 'OK\tHallspeak config\tPinned to %s (loopback backend + Caddy :80/:443)\t0\n' "${hallspeak_ip}"
    else
      printf 'FAIL\tHallspeak config\t/opt/hallspeak/.env or Caddyfile not hardened for %s\t1\n' "${hallspeak_ip}"
    fi
  else
    printf 'FAIL\tHallspeak config\t/opt/hallspeak stack files missing\t1\n'
  fi

  # 4. Running containers & HTTP/HTTPS readiness
  local https_ok=0 http_ok=0
  curl -skf --max-time 2 "https://127.0.0.1/api/version" >/dev/null 2>&1 && https_ok=1
  curl -sf --max-time 2 "http://127.0.0.1/api/version" >/dev/null 2>&1 && http_ok=1
  if (( https_ok == 1 && http_ok == 1 )) && systemctl is-enabled --quiet hallspeak.service 2>/dev/null; then
    printf 'OK\tHallspeak & Caddy stack\tRunning (:443 HTTPS + :80 HTTP responding, boot-enabled)\t0\n'
  else
    printf 'FAIL\tHallspeak & Caddy stack\tStack not responding on :443/:80 or hallspeak.service disabled\t1\n'
  fi

  # 5. First-run Hallspeak admin account check
  if (( https_ok == 1 )); then
    local loc
    loc="$(curl -skI --max-time 2 "https://127.0.0.1/admin" 2>/dev/null | awk 'tolower($1)=="location:" {gsub(/\r/,"",$2); print $2; exit}' || true)"
    if [[ "${loc}" == *"/setup"* ]]; then
      printf 'WARN\tHallspeak admin account\tNot created yet (press [o] to open /admin setup wizard)\t0\n'
    elif [[ -n "${loc}" ]]; then
      printf 'OK\tHallspeak admin account\tCreated (redirects to %s)\t0\n' "${loc}"
    fi
  fi

  # 6. Wired Ethernet static IP + carrier persistence
  local eth_dev
  eth_dev="$(nmcli -t -f DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
  if [[ -z "${eth_dev}" ]]; then
    eth_dev="$(ip -o link show | awk -F': ' '$2 ~ /^(en|eth)/ {print $2; exit}' || true)"
  fi
  if [[ -z "${eth_dev}" ]]; then
    printf 'FAIL\tWired Ethernet\tNo Ethernet interface detected\t0\n'
  else
    local has_kit_ip=0 extra_ips=0 cidr
    while read -r cidr; do
      [[ -z "${cidr}" ]] && continue
      if [[ "${cidr}" == "${hallspeak_ip}/24" ]]; then
        has_kit_ip=1
      else
        extra_ips=1
      fi
    done < <(ip -4 -o addr show dev "${eth_dev}" | awk '{print $4}')

    if (( has_kit_ip == 1 && extra_ips == 0 )) && [[ -f /etc/NetworkManager/conf.d/99-hallspeak-carrier.conf ]]; then
      printf 'OK\tWired Ethernet\t%s pinned to %s/24 (ignore-carrier enabled)\t0\n' "${eth_dev}" "${hallspeak_ip}"
    elif (( has_kit_ip == 1 && extra_ips == 1 )); then
      printf 'FAIL\tWired Ethernet\tTemporary setup IP still bound on %s alongside %s/24\t1\n' "${eth_dev}" "${hallspeak_ip}"
    else
      printf 'FAIL\tWired Ethernet\t%s not pinned to %s/24 with carrier persistence\t1\n' "${eth_dev}" "${hallspeak_ip}"
    fi
  fi

  # 7. UFW firewall
  if [[ "${EUID}" -eq 0 ]] && command -v ufw >/dev/null 2>&1; then
    local ufw_out
    ufw_out="$(ufw status verbose 2>/dev/null || true)"
    if grep -q '^Status: active' <<<"${ufw_out}" \
      && grep -q '^Default: deny (incoming), allow (outgoing)' <<<"${ufw_out}" \
      && grep -qE '^80/tcp[[:space:]]+ALLOW IN' <<<"${ufw_out}" \
      && grep -qE '^443/tcp[[:space:]]+ALLOW IN' <<<"${ufw_out}" \
      && grep -qE "^${rtc_start}:${rtc_end}/tcp[[:space:]]+ALLOW IN" <<<"${ufw_out}" \
      && grep -qE "^${rtc_start}:${rtc_end}/udp[[:space:]]+ALLOW IN" <<<"${ufw_out}"; then
      printf 'OK\tUFW firewall\tActive (80, 443, %s-%s tcp/udp allowed; incoming denied)\t0\n' "${rtc_start}" "${rtc_end}"
    else
      printf 'FAIL\tUFW firewall\tInactive or rules out of spec\t1\n'
    fi
  elif ! command -v ufw >/dev/null 2>&1; then
    printf 'FAIL\tUFW firewall\tufw package not installed\t1\n'
  else
    printf 'INFO\tUFW firewall\tRun as root (sudo) to verify firewall rules\t0\n'
  fi

  # 8. Suspend mask & persistent journald
  local sleep_state
  sleep_state="$(systemctl is-enabled sleep.target 2>/dev/null || true)"
  if [[ "${sleep_state}" == "masked" ]] \
    && [[ -f /etc/systemd/logind.conf.d/99-hallspeak-nosleep.conf ]] \
    && [[ -f /etc/systemd/journald.conf.d/99-hallspeak-persist.conf ]]; then
    printf 'OK\tPower & journal persistence\tLid/idle sleep disabled; journald capped at 200M\t0\n'
  else
    printf 'FAIL\tPower & journal persistence\tSleep mask, logind nosleep, or journald cap missing\t1\n'
  fi

  # 9. Desktop shortcuts
  local user_home=""
  user_home="$(resolve_desktop_user_home || true)"
  if [[ -n "${user_home}" ]]; then
    if [[ -x "${user_home}/Desktop/hallspeak-admin.desktop" && -x "${user_home}/Desktop/hallspeak-guest-qr.desktop" ]]; then
      printf 'OK\tDesktop launchers\tHallspeak Admin and Guest QR Code installed\t0\n'
    else
      printf 'FAIL\tDesktop launchers\tMissing desktop shortcuts in %s/Desktop\t1\n' "${user_home}"
    fi
  fi

  # 10. Bluetooth & Wi-Fi state
  if systemctl is-active --quiet bluetooth.service 2>/dev/null; then
    printf 'FAIL\tBluetooth radio\tbluetooth.service is still active\t1\n'
  else
    printf 'OK\tBluetooth radio\tDisabled\t0\n'
  fi

  local wifi_radio="unknown"
  command -v nmcli >/dev/null 2>&1 && wifi_radio="$(nmcli radio wifi 2>/dev/null || echo unknown)"
  if [[ "${wifi_radio}" == "disabled" ]]; then
    printf 'OK\tLaptop Wi-Fi\tDISABLED (locked down for event; press [w] to enable)\t0\n'
  else
    printf 'INFO\tLaptop Wi-Fi\tENABLED (setup/debug mode; press [w] to lock down for event)\t0\n'
  fi

  # 11. Model-specific laptop driver checks
  load_driver laptop "${LAPTOP_MODEL}"
  if declare -F driver_laptop_check >/dev/null 2>&1; then
    driver_laptop_check
  fi
}

check_single_role() {
  local category="$1"
  case "${category}" in
    laptop)
      check_laptop_role
      ;;
    router)
      load_driver router "${ROUTER_MODEL}"
      driver_router_check
      ;;
    wap)
      load_driver wap "${WAP_MODEL}"
      driver_wap_check
      ;;
    switch)
      load_driver switch "${SWITCH_MODEL}"
      driver_switch_check
      ;;
  esac
}

collect_all_checks_json() {
  load_saved_hardware_selection
  local has_profile=1
  if [[ ! -f "${HARDWARE_STATE_FILE}" || -z "${LAPTOP_MODEL}" || -z "${ROUTER_MODEL}" || -z "${WAP_MODEL}" || -z "${SWITCH_MODEL}" ]]; then
    has_profile=0
  fi

  [[ -z "${LAPTOP_MODEL}" ]] && LAPTOP_MODEL="$(list_supported_drivers laptop | awk -F'\t' 'NR==1{print $1}')"
  [[ -z "${ROUTER_MODEL}" ]] && ROUTER_MODEL="$(list_supported_drivers router | awk -F'\t' 'NR==1{print $1}')"
  [[ -z "${WAP_MODEL}" ]]    && WAP_MODEL="$(list_supported_drivers wap | awk -F'\t' 'NR==1{print $1}')"
  [[ -z "${SWITCH_MODEL}" ]] && SWITCH_MODEL="$(list_supported_drivers switch | awk -F'\t' 'NR==1{print $1}')"

  local tmp_dir
  tmp_dir="$(mktemp -d)"
  # Run local host checks first so router/WAP temporary factory-subnet probes never race with check_laptop_role's IP check.
  check_single_role laptop >"${tmp_dir}/laptop.tsv" 2>/dev/null || true &
  local pid_l=$!
  check_single_role switch >"${tmp_dir}/switch.tsv" 2>/dev/null || true &
  local pid_s=$!
  wait "${pid_l}" "${pid_s}" || true

  check_single_role router >"${tmp_dir}/router.tsv" 2>/dev/null || true &
  local pid_r=$!
  check_single_role wap >"${tmp_dir}/wap.tsv" 2>/dev/null || true &
  local pid_w=$!
  wait "${pid_r}" "${pid_w}" || true

  local laptop_name router_name wap_name switch_name
  laptop_name="$(driver_display_name laptop "${LAPTOP_MODEL}")"
  router_name="$(driver_display_name router "${ROUTER_MODEL}")"
  wap_name="$(driver_display_name wap "${WAP_MODEL}")"
  switch_name="$(driver_display_name switch "${SWITCH_MODEL}")"

  list_supported_drivers laptop >"${tmp_dir}/drivers_laptop.tsv"
  list_supported_drivers router >"${tmp_dir}/drivers_router.tsv"
  list_supported_drivers wap >"${tmp_dir}/drivers_wap.tsv"
  list_supported_drivers switch >"${tmp_dir}/drivers_switch.tsv"

  python3 - "${tmp_dir}" "${has_profile}" \
    "${LAPTOP_MODEL}" "${laptop_name}" \
    "${ROUTER_MODEL}" "${router_name}" \
    "${WAP_MODEL}" "${wap_name}" \
    "${SWITCH_MODEL}" "${switch_name}" <<'PY'
import json, os, sys

tmp_dir = sys.argv[1]
has_profile = sys.argv[2] == "1"
roles_meta = [
    ("laptop", "Laptop", sys.argv[3], sys.argv[4]),
    ("router", "Router", sys.argv[5], sys.argv[6]),
    ("wap",    "WAP",    sys.argv[7], sys.argv[8]),
    ("switch", "Switch", sys.argv[9], sys.argv[10]),
]

def read_drivers(cat):
    out = []
    p = os.path.join(tmp_dir, f"drivers_{cat}.tsv")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t", 1)
                if len(parts) == 2 and parts[0]:
                    out.append({"id": parts[0], "name": parts[1]})
    return out

roles = []
for cat, label, model_id, model_name in roles_meta:
    checks = []
    p = os.path.join(tmp_dir, f"{cat}.tsv")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 4:
                    checks.append({
                        "status": parts[0],
                        "name": parts[1],
                        "detail": parts[2],
                        "fixable": parts[3] == "1",
                    })

    fails = [c for c in checks if c["status"] == "FAIL"]
    warns = [c for c in checks if c["status"] == "WARN"]
    fixable_items = [c for c in checks if c["fixable"] and c["status"] in ("FAIL", "WARN")]
    unplugged = any(
        c["status"] == "WARN" and ("unplugged" in c["detail"].lower() or "no cable link" in c["detail"].lower())
        for c in checks
    )

    if fails:
        state = "NEEDS_FIX"
        summary = fails[0]["detail"]
    elif fixable_items:
        state = "NEEDS_FIX"
        summary = fixable_items[0]["detail"]
    elif unplugged:
        state = "UNPLUGGED"
        summary = warns[0]["detail"]
    elif warns:
        state = "ATTENTION"
        summary = warns[0]["detail"]
    else:
        state = "READY"
        ok_count = sum(1 for c in checks if c["status"] == "OK")
        summary = f"All checks passed ({ok_count} OK)"

    roles.append({
        "category": cat,
        "label": label,
        "model_id": model_id,
        "model_name": model_name,
        "state": state,
        "fixable": bool(fixable_items),
        "summary": summary,
        "checks": checks,
        "supported_drivers": read_drivers(cat),
    })

print(json.dumps({
    "has_profile": has_profile,
    "is_root": os.geteuid() == 0,
    "roles": roles,
}, indent=2))
PY
  rm -rf "${tmp_dir}"
}
