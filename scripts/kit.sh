#!/usr/bin/env bash
# Interactive Hallspeak Kit TUI: live status dashboard + automated setup/fix orchestrator.
#
# Usage:
#   ./kit.sh                      # launch interactive TUI (prompts via sudo; setup + check dashboard)
#   sudo ./kit.sh --check         # print non-interactive status report (exit 0 ready, 1 needs fix)
#   sudo ./kit.sh --json          # emit raw status JSON
#   sudo ./kit.sh --select-only [--yes] [--laptop ID] [--router ID] [--wap ID] [--switch ID]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/checks.sh
source "${SCRIPT_DIR}/lib/checks.sh"

MODE="tui"
NO_SUDO=0
AUTO_YES=0
CLI_LAPTOP=""
CLI_ROUTER=""
CLI_WAP=""
CLI_SWITCH=""

while (( $# > 0 )); do
  case "$1" in
    --check|-c|status)
      MODE="check"
      shift
      ;;
    --json)
      MODE="json"
      shift
      ;;
    --select-only)
      MODE="select"
      shift
      ;;
    --no-sudo)
      NO_SUDO=1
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
      sed -n '2,8p' "$0" | sed 's/^# \?//'
      exit 0
      ;;
    *)
      echo "Unknown option: $1 (try --help)" >&2
      exit 1
      ;;
  esac
done

if [[ "${MODE}" == "select" ]]; then
  if [[ "${EUID}" -ne 0 ]]; then
    echo "Run as root: sudo $0 --select-only ..." >&2
    exit 1
  fi
  FORCE_PROMPT=1
  if [[ -n "${CLI_LAPTOP}" && -n "${CLI_ROUTER}" && -n "${CLI_WAP}" && -n "${CLI_SWITCH}" ]]; then
    FORCE_PROMPT=0
  fi
  ensure_hardware_selection "${FORCE_PROMPT}" "${AUTO_YES}" "${CLI_LAPTOP}" "${CLI_ROUTER}" "${CLI_WAP}" "${CLI_SWITCH}"
  exit 0
fi

if [[ "${MODE}" == "json" ]]; then
  collect_all_checks_json
  exit 0
fi

if [[ "${MODE}" == "check" ]]; then
  json_out="$(collect_all_checks_json)"
  JSON_PAYLOAD="${json_out}" python3 - <<'PY'
import json, os, sys

data = json.loads(os.environ["JSON_PAYLOAD"])
use_color = sys.stdout.isatty()

def color(code, text):
    return f"\033[{code}m{text}\033[0m" if use_color else text

badge_map = {
    "READY":     color("1;32", "[READY]    "),
    "NEEDS_FIX": color("1;31", "[NEEDS FIX]"),
    "UNPLUGGED": color("1;33", "[UNPLUGGED]"),
    "ATTENTION": color("1;33", "[ATTENTION]"),
}
chk_map = {
    "OK":   color("32", "[OK]  "),
    "FAIL": color("1;31", "[FAIL]"),
    "WARN": color("33", "[WARN]"),
    "INFO": color("36", "[INFO]"),
}

any_fail = False
for role in data["roles"]:
    if role["state"] == "NEEDS_FIX":
        any_fail = True
    b = badge_map.get(role["state"], role["state"])
    label = role["label"]
    mname = role["model_name"]
    mid = role["model_id"]
    print(f"{b} {label:<8} {mname} [{mid}]")
    for c in role["checks"]:
        cb = chk_map.get(c["status"], c["status"])
        cname = c["name"]
        cdetail = c["detail"]
        print(f"    {cb} {cname:<26} {cdetail}")
    print()

sys.exit(1 if any_fail else 0)
PY
  exit $?
fi

# Interactive TUI mode: elevate automatically via sudo unless already root or --no-sudo passed
if [[ "${EUID}" -ne 0 && "${NO_SUDO}" -eq 0 ]]; then
  if command -v sudo >/dev/null 2>&1; then
    exec sudo -E "$0"
  fi
fi

if [[ ! -t 0 || ! -t 1 ]]; then
  echo "Error: interactive TUI requires a terminal (TTY). Use '$0 --check' for non-interactive output." >&2
  exit 1
fi

exec python3 "${SCRIPT_DIR}/lib/tui.py"
