#!/usr/bin/env bash
# Top-level Hallspeak kit setup orchestrator.
# Prompts for supported laptop, router, WAP, and switch models, persists the profile,
# and runs laptop installation + hardening (or prints/runs next steps for other components).
#
# Usage:
#   sudo ./setup.sh                                   # ask hardware models + install & harden laptop
#   sudo ./setup.sh --select-only                     # ask/save hardware models only
#   sudo ./setup.sh --yes                             # accept defaults non-interactively
#   sudo ./setup.sh --laptop ID --router ID --wap ID --switch ID
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/hardware.sh
source "${SCRIPT_DIR}/lib/hardware.sh"

SELECT_ONLY=0
AUTO_YES=0
CLI_LAPTOP=""
CLI_ROUTER=""
CLI_WAP=""
CLI_SWITCH=""

while (( $# > 0 )); do
  case "$1" in
    --select-only)
      SELECT_ONLY=1
      shift
      ;;
    -y|--yes|--non-interactive)
      AUTO_YES=1
      shift
      ;;
    --laptop)
      CLI_LAPTOP="${2:?--laptop requires a driver ID}"
      shift 2
      ;;
    --router)
      CLI_ROUTER="${2:?--router requires a driver ID}"
      shift 2
      ;;
    --wap)
      CLI_WAP="${2:?--wap requires a driver ID}"
      shift 2
      ;;
    --switch)
      CLI_SWITCH="${2:?--switch requires a driver ID}"
      shift 2
      ;;
    -h|--help)
      sed -n '2,10p' "$0" | sed 's/^# \?//'
      exit 0
      ;;
    *)
      echo "Unknown option: $1 (try --help)" >&2
      exit 1
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0 $*" >&2
  exit 1
fi

FORCE_PROMPT=1
if [[ -n "${CLI_LAPTOP}" && -n "${CLI_ROUTER}" && -n "${CLI_WAP}" && -n "${CLI_SWITCH}" ]]; then
  FORCE_PROMPT=0
fi

ensure_hardware_selection "${FORCE_PROMPT}" "${AUTO_YES}" "${CLI_LAPTOP}" "${CLI_ROUTER}" "${CLI_WAP}" "${CLI_SWITCH}"

if (( SELECT_ONLY == 1 )); then
  echo "Saved hardware selection to ${HARDWARE_STATE_FILE}."
  exit 0
fi

"${SCRIPT_DIR}/install.sh" --yes
"${SCRIPT_DIR}/harden.sh" --yes

cat <<EOF

Laptop setup complete. Next steps for the remaining kit hardware:
  - Router ($(driver_display_name router "${ROUTER_MODEL}")): plug laptop Ethernet into router LAN and run 'sudo ./configure-router.sh'
  - WAP ($(driver_display_name wap "${WAP_MODEL}")): plug laptop Ethernet into WAP and run 'sudo ./configure-wap.sh'
  - Switch ($(driver_display_name switch "${SWITCH_MODEL}")): run './configure-switch.sh' for port & power labeling
EOF
