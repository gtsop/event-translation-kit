#!/usr/bin/env bash
# Hardware driver for Lenovo ThinkPad X201 laptop.

driver_laptop_install() {
  return 0
}

driver_laptop_harden() {
  local app_user="$1" user_uid="$2"
  # Keep the X201 running with the lid closed on an interpreter table without XFCE locking the screen.
  if [[ "${app_user}" != "root" ]] && command -v xfconf-query >/dev/null 2>&1 && [[ -S "/run/user/${user_uid}/bus" ]]; then
    local dbus_env=(sudo -u "${app_user}" env "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${user_uid}/bus")
    "${dbus_env[@]}" xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/logind-handle-lid-switch -n -t bool -s true 2>/dev/null || true
    "${dbus_env[@]}" xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/lid-action-on-ac -n -t uint -s 0 2>/dev/null || true
    "${dbus_env[@]}" xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/lid-action-on-battery -n -t uint -s 0 2>/dev/null || true
    "${dbus_env[@]}" xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/lock-screen-suspend-hibernate -n -t bool -s false 2>/dev/null || true
    "${dbus_env[@]}" xfconf-query -c xfce4-screensaver -p /lock/enabled -n -t bool -s false 2>/dev/null || true
  fi
}

# Emits: STATUS<TAB>NAME<TAB>DETAIL<TAB>FIXABLE
driver_laptop_check() {
  if dpkg-query -W -f='${Status}' lm-sensors 2>/dev/null | grep -qx 'install ok installed'; then
    local max_temp=""
    if command -v sensors >/dev/null 2>&1; then
      max_temp="$(sensors 2>/dev/null | awk '
        /Core [0-9]+:|temp1:/ {
          for (i = 1; i <= NF; i++) {
            if ($i ~ /^\+[0-9]+(\.[0-9]+)?°C$/) {
              val = $i; gsub(/[^0-9.]/, "", val)
              if (val + 0 > max + 0) max = val
            }
          }
        }
        END { if (max != "") print max }
      ' || true)"
    fi
    if [[ -n "${max_temp}" ]]; then
      local over_hot
      over_hot="$(awk -v t="${max_temp}" 'BEGIN { print (t + 0 >= 80.0) ? 1 : 0 }')"
      if (( over_hot == 1 )); then
        printf 'WARN\tCPU thermals\t%s C (above 80 C; clean heatsink or repaste)\t0\n' "${max_temp}"
      else
        printf 'OK\tCPU thermals\t%s C (lm-sensors installed)\t0\n' "${max_temp}"
      fi
    else
      printf 'OK\tThermal monitoring\tlm-sensors installed\t0\n'
    fi
  else
    printf 'FAIL\tThermal monitoring\tlm-sensors package missing\t1\n'
  fi

  local year
  year="$(date +%Y)"
  if (( year < 2025 )); then
    printf 'FAIL\tRTC / CMOS clock\tSystem year is %s (check BIOS clock & CR2032 battery)\t0\n' "${year}"
  else
    printf 'OK\tRTC / CMOS clock\t%s\t0\n' "$(date '+%Y-%m-%d %H:%M %Z')"
  fi
}

driver_laptop_diagnostics() {
  echo "--- free -h ---"
  free -h
  echo "--- sensors (ThinkPad X201 thermals) ---"
  sensors 2>/dev/null || echo "(lm-sensors not installed or no sensors)"
  echo "--- block devices ---"
  lsblk -o NAME,SIZE,MODEL,ROTA,TYPE,MOUNTPOINT
  echo "--- SMART (if smartctl exists) ---"
  if command -v smartctl >/dev/null 2>&1; then
    local disk
    for disk in /dev/sd[a-z] /dev/nvme[0-9]n[0-9]; do
      [[ -b "${disk}" ]] || continue
      echo "# ${disk}"
      smartctl -H "${disk}" 2>/dev/null || true
      smartctl -A "${disk}" 2>/dev/null | head -n 40 || true
    done
  else
    echo "Install with: apt-get install -y smartmontools"
  fi
  echo "--- dmesg -T | tail -n 80 ---"
  dmesg -T 2>/dev/null | tail -n 80 || true
}
