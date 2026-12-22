#!/usr/bin/env bash
# Hardware driver for Lenovo ThinkPad X201 laptop.

driver_laptop_install() {
  # Base Xubuntu/XFCE + Docker setup in install.sh covers all X201 install requirements.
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
