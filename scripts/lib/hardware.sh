#!/usr/bin/env bash
# Shared hardware discovery, selection, and driver loader.
# Discovers drivers under hardware/<category>/<model>/{driver.conf,driver.sh}
# and persists active selections in /opt/hallspeak/hardware.conf.

HARDWARE_STATE_FILE="${HALLSPEAK_HARDWARE_CONF:-/opt/hallspeak/hardware.conf}"

resolve_hardware_root() {
  local lib_dir repo_candidate
  lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  repo_candidate="$(cd "${lib_dir}/../.." && pwd)/hardware"
  if [[ -d "${repo_candidate}" ]]; then
    printf '%s\n' "${repo_candidate}"
    return 0
  fi
  if [[ -d "/opt/hallspeak/hardware" ]]; then
    printf '%s\n' "/opt/hallspeak/hardware"
    return 0
  fi
  echo "Error: hardware drivers directory not found (checked ${repo_candidate} and /opt/hallspeak/hardware)." >&2
  return 1
}

# Outputs "<id>\t<name>" lines for a category (laptop | router | wap | switch).
list_supported_drivers() {
  local category="$1" hw_root dir conf id name
  hw_root="$(resolve_hardware_root)"
  for dir in "${hw_root}/${category}"/*; do
    [[ -d "${dir}" ]] || continue
    conf="${dir}/driver.conf"
    [[ -f "${conf}" ]] || continue
    id="$(awk -F= '/^DRIVER_ID=/{gsub(/^["'\''[:space:]]+|["'\''[:space:]]+$/,"",$2); print $2; exit}' "${conf}")"
    name="$(awk -F= '/^DRIVER_NAME=/{sub(/^[^=]*=/,""); gsub(/^["'\''[:space:]]+|["'\''[:space:]]+$/,""); print; exit}' "${conf}")"
    [[ -n "${id}" ]] || id="$(basename "${dir}")"
    [[ -n "${name}" ]] || name="${id}"
    printf '%s\t%s\n' "${id}" "${name}"
  done
}

driver_exists() {
  local category="$1" model="$2" hw_root
  [[ -n "${model}" ]] || return 1
  hw_root="$(resolve_hardware_root)"
  [[ -f "${hw_root}/${category}/${model}/driver.conf" && -f "${hw_root}/${category}/${model}/driver.sh" ]]
}

driver_display_name() {
  local category="$1" model="$2" hw_root conf name
  hw_root="$(resolve_hardware_root)"
  conf="${hw_root}/${category}/${model}/driver.conf"
  if [[ -f "${conf}" ]]; then
    name="$(awk -F= '/^DRIVER_NAME=/{sub(/^[^=]*=/,""); gsub(/^["'\''[:space:]]+|["'\''[:space:]]+$/,""); print; exit}' "${conf}")"
    [[ -n "${name}" ]] && { printf '%s\n' "${name}"; return 0; }
  fi
  printf '%s\n' "${model}"
}

get_hardware_state_kv() {
  local key="$1"
  [[ -f "${HARDWARE_STATE_FILE}" ]] || return 0
  awk -F= -v k="${key}" '$1 == k { sub(/^[^=]*=/, ""); gsub(/^[[:space:]"'\'']+|[[:space:]"'\'']+$/, ""); print; exit }' "${HARDWARE_STATE_FILE}" 2>/dev/null || true
}

set_hardware_state_kv() {
  [[ "${EUID}" -eq 0 ]] || return 0
  local key="$1" val="$2" dir tmp
  dir="$(dirname "${HARDWARE_STATE_FILE}")"
  mkdir -p "${dir}"
  tmp="$(mktemp)"
  if [[ -f "${HARDWARE_STATE_FILE}" ]]; then
    awk -v k="${key}" -v v="${val}" '
      BEGIN { done = 0 }
      index($0, k "=") == 1 { print k "=" v; done = 1; next }
      { print }
      END { if (!done) print k "=" v }
    ' "${HARDWARE_STATE_FILE}" >"${tmp}"
  else
    printf '%s=%s\n' "${key}" "${val}" >"${tmp}"
  fi
  if [[ ! -f "${HARDWARE_STATE_FILE}" ]] || ! cmp -s "${tmp}" "${HARDWARE_STATE_FILE}"; then
    cat "${tmp}" >"${HARDWARE_STATE_FILE}"
    chmod 0644 "${HARDWARE_STATE_FILE}"
  fi
  rm -f "${tmp}"
}

load_saved_hardware_selection() {
  LAPTOP_MODEL="${HALLSPEAK_LAPTOP:-$(get_hardware_state_kv LAPTOP_MODEL)}"
  ROUTER_MODEL="${HALLSPEAK_ROUTER:-$(get_hardware_state_kv ROUTER_MODEL)}"
  WAP_MODEL="${HALLSPEAK_WAP:-$(get_hardware_state_kv WAP_MODEL)}"
  SWITCH_MODEL="${HALLSPEAK_SWITCH:-$(get_hardware_state_kv SWITCH_MODEL)}"
}

save_hardware_selection() {
  [[ "${EUID}" -eq 0 ]] || return 0
  local prev_switch
  prev_switch="$(get_hardware_state_kv SWITCH_MODEL)"
  set_hardware_state_kv "LAPTOP_MODEL" "${LAPTOP_MODEL}"
  set_hardware_state_kv "ROUTER_MODEL" "${ROUTER_MODEL}"
  set_hardware_state_kv "WAP_MODEL" "${WAP_MODEL}"
  set_hardware_state_kv "SWITCH_MODEL" "${SWITCH_MODEL}"
  if [[ -n "${prev_switch}" && "${prev_switch}" != "${SWITCH_MODEL}" ]]; then
    set_hardware_state_kv "SWITCH_LABELS_CONFIRMED" "0"
  fi
}

category_label() {
  case "$1" in
    laptop) printf 'Laptop' ;;
    router) printf 'Router' ;;
    wap)    printf 'Wireless Access Point (WAP)' ;;
    switch) printf 'Ethernet Switch' ;;
    *)      printf '%s' "$1" ;;
  esac
}

prompt_category_model() {
  local category="$1" current_val="$2" force_prompt="${3:-0}" auto_yes="${4:-0}"
  local ids=() names=() id name
  while IFS=$'\t' read -r id name; do
    [[ -n "${id}" ]] || continue
    ids+=("${id}")
    names+=("${name}")
  done < <(list_supported_drivers "${category}")

  if (( ${#ids[@]} == 0 )); then
    echo "Error: no supported ${category} drivers found under hardware/${category}/." >&2
    return 1
  fi

  if [[ -n "${current_val}" ]] && ! driver_exists "${category}" "${current_val}"; then
    echo "Warning: unknown ${category} driver '${current_val}'; selecting from supported drivers." >&2
    current_val=""
  fi

  if [[ -n "${current_val}" && "${force_prompt}" != "1" ]]; then
    printf '%s\n' "${current_val}"
    return 0
  fi

  local default_idx=0 i
  if [[ -n "${current_val}" ]]; then
    for i in "${!ids[@]}"; do
      if [[ "${ids[$i]}" == "${current_val}" ]]; then
        default_idx="${i}"
        break
      fi
    done
  fi

  if [[ "${auto_yes}" == "1" || ! -t 0 ]]; then
    if [[ -n "${current_val}" ]]; then
      printf '%s\n' "${current_val}"
      return 0
    elif (( ${#ids[@]} == 1 )); then
      printf '%s\n' "${ids[0]}"
      return 0
    else
      echo "Error: multiple ${category} drivers exist; pass --${category} <id> in non-interactive mode." >&2
      return 1
    fi
  fi

  local label choice idx
  label="$(category_label "${category}")"
  echo >&2
  echo "Supported ${label} hardware:" >&2
  for i in "${!ids[@]}"; do
    printf '  %d) %s [%s]\n' "$((i + 1))" "${names[$i]}" "${ids[$i]}" >&2
  done

  while true; do
    read -r -p "Select ${category} [$((default_idx + 1)): ${ids[$default_idx]}]: " choice
    choice="${choice//[[:space:]]/}"
    if [[ -z "${choice}" ]]; then
      printf '%s\n' "${ids[$default_idx]}"
      return 0
    fi
    if [[ "${choice}" =~ ^[0-9]+$ ]]; then
      idx=$((choice - 1))
      if (( idx >= 0 && idx < ${#ids[@]} )); then
        printf '%s\n' "${ids[$idx]}"
        return 0
      fi
    fi
    for i in "${!ids[@]}"; do
      if [[ "${ids[$i]}" == "${choice}" ]]; then
        printf '%s\n' "${ids[$i]}"
        return 0
      fi
    done
    echo "Invalid selection '${choice}'. Enter a number (1-${#ids[@]}) or driver ID." >&2
  done
}

# Ensures LAPTOP_MODEL, ROUTER_MODEL, WAP_MODEL, SWITCH_MODEL are set and persisted.
# Pass force_prompt=1 to ask interactively even when hardware.conf already exists.
ensure_hardware_selection() {
  local force_prompt="${1:-0}" auto_yes="${2:-0}"
  local cli_laptop="${3:-}" cli_router="${4:-}" cli_wap="${5:-}" cli_switch="${6:-}"

  load_saved_hardware_selection
  [[ -n "${cli_laptop}" ]] && LAPTOP_MODEL="${cli_laptop}"
  [[ -n "${cli_router}" ]] && ROUTER_MODEL="${cli_router}"
  [[ -n "${cli_wap}" ]] && WAP_MODEL="${cli_wap}"
  [[ -n "${cli_switch}" ]] && SWITCH_MODEL="${cli_switch}"

  local need_header=0
  if [[ "${force_prompt}" == "1" || -z "${LAPTOP_MODEL}" || -z "${ROUTER_MODEL}" || -z "${WAP_MODEL}" || -z "${SWITCH_MODEL}" ]]; then
    if [[ "${auto_yes}" != "1" && -t 0 ]]; then
      need_header=1
    fi
  fi

  if (( need_header == 1 )); then
    echo "==> Select kit hardware models (press Enter to accept the default)" >&2
  fi

  LAPTOP_MODEL="$(prompt_category_model laptop "${LAPTOP_MODEL}" "${force_prompt}" "${auto_yes}")"
  ROUTER_MODEL="$(prompt_category_model router "${ROUTER_MODEL}" "${force_prompt}" "${auto_yes}")"
  WAP_MODEL="$(prompt_category_model wap "${WAP_MODEL}" "${force_prompt}" "${auto_yes}")"
  SWITCH_MODEL="$(prompt_category_model switch "${SWITCH_MODEL}" "${force_prompt}" "${auto_yes}")"

  save_hardware_selection
  echo "==> Active hardware profile: laptop=${LAPTOP_MODEL} ($(driver_display_name laptop "${LAPTOP_MODEL}")), router=${ROUTER_MODEL} ($(driver_display_name router "${ROUTER_MODEL}")), wap=${WAP_MODEL} ($(driver_display_name wap "${WAP_MODEL}")), switch=${SWITCH_MODEL} ($(driver_display_name switch "${SWITCH_MODEL}"))" >&2
}

# Ensure a single category model is known.
ensure_single_category_model() {
  local category="$1" cli_override="${2:-}" force_prompt="${3:-0}" auto_yes="${4:-0}"
  load_saved_hardware_selection
  local current=""
  case "${category}" in
    laptop) current="${cli_override:-${LAPTOP_MODEL}}" ;;
    router) current="${cli_override:-${ROUTER_MODEL}}" ;;
    wap)    current="${cli_override:-${WAP_MODEL}}" ;;
    switch) current="${cli_override:-${SWITCH_MODEL}}" ;;
    *) echo "Unknown hardware category: ${category}" >&2; return 1 ;;
  esac

  local chosen
  chosen="$(prompt_category_model "${category}" "${current}" "${force_prompt}" "${auto_yes}")"
  case "${category}" in
    laptop) LAPTOP_MODEL="${chosen}" ;;
    router) ROUTER_MODEL="${chosen}" ;;
    wap)    WAP_MODEL="${chosen}" ;;
    switch) SWITCH_MODEL="${chosen}" ;;
  esac
  printf '%s\n' "${chosen}"
}

load_driver() {
  local category="$1" model="$2" hw_root dir
  hw_root="$(resolve_hardware_root)"
  dir="${hw_root}/${category}/${model}"
  if [[ ! -f "${dir}/driver.conf" || ! -f "${dir}/driver.sh" ]]; then
    echo "Error: hardware driver '${category}/${model}' is missing (${dir})." >&2
    return 1
  fi
  # shellcheck disable=SC1090
  source "${dir}/driver.conf"
  # shellcheck disable=SC1090
  source "${dir}/driver.sh"
}
