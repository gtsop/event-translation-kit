#!/usr/bin/env bash
# Configure or display port/power labeling for the kit's Ethernet switch driver.
#
# Usage:
#   ./configure-switch.sh                 # show switch setup / labeling steps
#   ./configure-switch.sh --switch ID     # override switch driver
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/hardware.sh
source "${SCRIPT_DIR}/lib/hardware.sh"

CLI_SWITCH=""
RESELECT=0
AUTO_YES=0
DRIVER_ARGS=()

while (( $# > 0 )); do
  case "$1" in
    --switch)
      CLI_SWITCH="${2:?--switch requires a driver ID}"
      shift 2
      ;;
    --reselect)
      RESELECT=1
      shift
      ;;
    -y|--yes|--non-interactive)
      AUTO_YES=1
      shift
      ;;
    -h|--help)
      sed -n '2,6p' "$0" | sed 's/^# \?//'
      echo
      echo "Supported switch drivers:"
      list_supported_drivers switch | awk -F'\t' '{printf "  - %s (%s)\n", $1, $2}'
      exit 0
      ;;
    *)
      DRIVER_ARGS+=("$1")
      shift
      ;;
  esac
done

MODEL="$(ensure_single_category_model switch "${CLI_SWITCH}" "${RESELECT}" "${AUTO_YES}")"
load_driver switch "${MODEL}"
driver_switch_configure "${DRIVER_ARGS[@]}"
