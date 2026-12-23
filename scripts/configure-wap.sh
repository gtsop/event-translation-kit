#!/usr/bin/env bash
# Configure the kit's Wireless Access Point (WAP) headlessly using the selected WAP hardware driver.
#
# Usage:
#   sudo ./configure-wap.sh                     # init + firmware check + headless WAP config
#   sudo ./configure-wap.sh --reset             # factory-wipe WAP first (requires current admin password if initialized)
#   sudo ./configure-wap.sh --skip-update       # init (if needed) + WAP config only
#   sudo ./configure-wap.sh --fw FILE.bin|.zip  # flash specific firmware image + WAP config
#   sudo ./configure-wap.sh --ip 10.10.10.3 --channel 44 --txpower middle  # provision a 2nd expansion WAP
#   sudo ./configure-wap.sh --wap ID            # override WAP driver
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/hardware.sh
source "${SCRIPT_DIR}/lib/hardware.sh"

CLI_WAP=""
RESELECT=0
AUTO_YES=0
DRIVER_ARGS=()

while (( $# > 0 )); do
  case "$1" in
    --wap)
      CLI_WAP="${2:?--wap requires a driver ID}"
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
      sed -n '2,10p' "$0" | sed 's/^# \?//'
      echo
      echo "Supported WAP drivers:"
      list_supported_drivers wap | awk -F'\t' '{printf "  - %s (%s)\n", $1, $2}'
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

MODEL="$(ensure_single_category_model wap "${CLI_WAP}" "${RESELECT}" "${AUTO_YES}")"
echo "==> Using WAP driver: ${MODEL} ($(driver_display_name wap "${MODEL}"))"
load_driver wap "${MODEL}"
driver_wap_configure "${DRIVER_ARGS[@]}"
