#!/usr/bin/env bash
# Collect evidence after an X201 kernel panic / freeze, and arm persistence for the next one.
# Safe to run multiple times:
#   sudo ./debug-crash.sh               # arm persistent journal + collect crash report
#   sudo ./debug-crash.sh --setup-only  # only ensure persistent journal is enabled
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo ./debug-crash.sh" >&2
  exit 1
fi

SETUP_ONLY=0
[[ "${1:-}" == "--setup-only" ]] && SETUP_ONLY=1

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_DIR="${CRASH_REPORT_DIR:-/var/tmp/hallspeak-crash-${STAMP}}"
mkdir -p "${OUT_DIR}"
REPORT="${OUT_DIR}/report.txt"

log() { printf '%s\n' "$*" | tee -a "${REPORT}"; }
section() {
  log ""
  log "================================================================================"
  log "$*"
  log "================================================================================"
}

section "Hallspeak X201 crash debug — ${STAMP}"
log "Hostname: $(hostname)"
log "Kernel:   $(uname -a)"
log "Uptime:   $(uptime)"

section "1. Persistent journal (so the next panic survives reboot)"
mkdir -p /var/log/journal /etc/systemd/journald.conf.d
systemd-tmpfiles --create --prefix /var/log/journal >/dev/null 2>&1 || true

JOURNAL_CONF=/etc/systemd/journald.conf.d/99-hallspeak-persist.conf
tmp_jconf="$(mktemp)"
cat >"${tmp_jconf}" <<'EOF'
[Journal]
Storage=persistent
SystemMaxUse=200M
EOF
chmod 0644 "${tmp_jconf}"
if [[ -f "${JOURNAL_CONF}" ]] && cmp -s "${tmp_jconf}" "${JOURNAL_CONF}"; then
  rm -f "${tmp_jconf}"
  log "Persistent journal already configured."
else
  mv "${tmp_jconf}" "${JOURNAL_CONF}"
  systemctl restart systemd-journald
  log "Configured persistent journal (/var/log/journal, max ~200M)."
fi
log "Boots known to journalctl:"
journalctl --list-boots 2>/dev/null | tee -a "${REPORT}" || log "(journalctl --list-boots unavailable)"

if [[ "${SETUP_ONLY}" -eq 1 ]]; then
  section "Setup only — done"
  log "Next panic: photograph the screen, reboot, then run: sudo $0"
  log "Also check: ls /sys/fs/pstore"
  echo "Setup complete. Report stub: ${REPORT}"
  exit 0
fi

section "2. Previous boot — kernel log (Oops / BUG / panic / Call Trace)"
if journalctl -k -b -1 --no-pager >"${OUT_DIR}/kernel-prev-boot.log" 2>/dev/null && [[ -s "${OUT_DIR}/kernel-prev-boot.log" ]]; then
  log "Wrote ${OUT_DIR}/kernel-prev-boot.log"
  if grep -nE 'Oops:|BUG:|Kernel panic|Call Trace:|general protection|unable to handle|watchdog: BUG|hung_task|Out of memory|oom-kill|mce:|Hardware Error' \
    "${OUT_DIR}/kernel-prev-boot.log" >"${OUT_DIR}/kernel-prev-boot-hits.txt" 2>/dev/null; then
    log "Matches:"
    tee -a "${REPORT}" <"${OUT_DIR}/kernel-prev-boot-hits.txt"
  else
    log "No classic panic/Oops/MCE strings in previous-boot kernel log (hard freeze may not have flushed)."
  fi
else
  rm -f "${OUT_DIR}/kernel-prev-boot.log"
  log "No previous boot in journal (-b -1). Either first boot after enabling persist, or journal was volatile."
fi

section "3. Previous boot — priority err and above"
if journalctl -b -1 -p err..alert --no-pager >"${OUT_DIR}/err-prev-boot.log" 2>/dev/null && [[ -s "${OUT_DIR}/err-prev-boot.log" ]]; then
  log "Wrote ${OUT_DIR}/err-prev-boot.log"
else
  rm -f "${OUT_DIR}/err-prev-boot.log"
  log "No previous-boot err journal."
fi

section "4. Current boot — recent kernel errors"
journalctl -k -b 0 -p err..alert --no-pager | tee -a "${REPORT}" | tee "${OUT_DIR}/err-current-boot.log" >/dev/null || true

section "5. pstore (firmware/ramoops panic remnants across reboot)"
if [[ -d /sys/fs/pstore ]]; then
  ls -la /sys/fs/pstore | tee -a "${REPORT}" | tee "${OUT_DIR}/pstore-ls.txt" >/dev/null
  shopt -s nullglob
  for f in /sys/fs/pstore/*; do
    base="$(basename "${f}")"
    cp -a "${f}" "${OUT_DIR}/pstore-${base}" 2>/dev/null || true
    log "--- ${f} ---"
    head -n 80 "${f}" 2>/dev/null | tee -a "${REPORT}" || true
  done
  shopt -u nullglob
else
  log "/sys/fs/pstore not present on this kernel/firmware."
fi

section "6. Hardware hints (X201)"
{
  echo "--- free -h ---"
  free -h
  echo "--- sensors ---"
  sensors 2>/dev/null || echo "(lm-sensors not installed or no sensors)"
  echo "--- block devices ---"
  lsblk -o NAME,SIZE,MODEL,ROTA,TYPE,MOUNTPOINT
  echo "--- SMART (if smartctl exists) ---"
  if command -v smartctl >/dev/null 2>&1; then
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
} | tee -a "${REPORT}" | tee "${OUT_DIR}/hardware.txt" >/dev/null

section "7. Hallspeak / Docker quick status"
{
  systemctl is-active hallspeak 2>/dev/null || true
  systemctl status hallspeak --no-pager -l 2>/dev/null | head -n 40 || true
  docker ps -a 2>/dev/null || true
  ip -4 addr show
  ip -4 route
} | tee -a "${REPORT}" | tee "${OUT_DIR}/hallspeak-status.txt" >/dev/null

section "Done"
log "Full bundle: ${OUT_DIR}"
log "Summary:     ${REPORT}"
log ""
log "If the machine hard-froze with a dump on screen: photograph it before reboot."
log "After the next crash: sudo $0"

APP_USER="${SUDO_USER:-$(logname 2>/dev/null || true)}"
if [[ -n "${APP_USER}" && "${APP_USER}" != "root" ]] && id "${APP_USER}" >/dev/null 2>&1; then
  APP_HOME="$(getent passwd "${APP_USER}" | cut -d: -f6 || true)"
  if [[ -n "${APP_HOME}" && -d "${APP_HOME}/Desktop" ]]; then
    DEST="${APP_HOME}/Desktop/hallspeak-crash-${STAMP}"
    rm -rf "${DEST}"
    cp -a "${OUT_DIR}" "${DEST}"
    chown -R "${APP_USER}:${APP_USER}" "${DEST}"
    log "Copied report to ${DEST}"
  fi
fi

echo
echo "Crash report written to: ${OUT_DIR}"
