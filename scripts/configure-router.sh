#!/usr/bin/env bash
# Configure the kit's router using the selected router hardware driver.
#
# Usage:
#   sudo ./configure-router.sh                  # init + firmware update + router config
#   sudo ./configure-router.sh --reset          # factory-wipe router first (requires current password if initialized)
#   sudo ./configure-router.sh --skip-update    # init (if needed) + router config only
#   sudo ./configure-router.sh --fw FILE.bin    # flash specific firmware image + router config
#   sudo ./configure-router.sh --router ID      # override router driver
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/hardware.sh
source "${SCRIPT_DIR}/lib/hardware.sh"

CLI_ROUTER=""
RESELECT=0
AUTO_YES=0
DRIVER_ARGS=()

while (( $# > 0 )); do
  case "$1" in
    --router)
      CLI_ROUTER="${2:?--router requires a driver ID}"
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
      sed -n '2,9p' "$0" | sed 's/^# \?//'
      echo
      echo "Supported router drivers:"
      list_supported_drivers router | awk -F'\t' '{printf "  - %s (%s)\n", $1, $2}'
      exit 0
      ;;
    *)
      DRIVER_ARGS+=("$1")
      shift
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0 $*" >&2
  exit 1
fi

MODEL="$(ensure_single_category_model router "${CLI_ROUTER}" "${RESELECT}" "${AUTO_YES}")"
echo "==> Using router driver: ${MODEL} ($(driver_display_name router "${MODEL}"))"
load_driver router "${MODEL}"
driver_router_configure "${DRIVER_ARGS[@]}"
