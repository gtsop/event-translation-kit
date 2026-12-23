"""Live compliance and health checks across Laptop, Router, WAP, and Switch."""

from __future__ import annotations

import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from hardware.base import (
    CATEGORIES,
    CATEGORY_SHORT_LABELS,
    CheckItem,
    HardwareCategory,
    LaptopDriver,
    detect_ethernet_device,
    list_ipv4_cidrs,
)
from hardware.registry import HardwareRegistry

from .common import (
    DEFAULT_APP_DIR,
    DEFAULT_HALLSPEAK_IP,
    DEFAULT_HALLSPEAK_VERSION,
    DEFAULT_RTC_PORT_START,
    bundle_is_synced,
    bundle_root,
    probe_local_http,
    read_env_file,
    resolve_desktop_user,
    ufw_rules_match_spec,
)


def _systemctl_check(subcmd: str, unit: str) -> str:
    proc = subprocess.run(
        ["systemctl", subcmd, unit],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip()


def check_laptop_role(
    laptop_driver: LaptopDriver,
    *,
    app_dir: Path = DEFAULT_APP_DIR,
) -> List[CheckItem]:
    env_map = read_env_file(app_dir / ".env")
    hallspeak_ip = os.environ.get("HALLSPEAK_IP") or env_map.get("PUBLIC_ADDRESS") or DEFAULT_HALLSPEAK_IP
    if hallspeak_ip == "127.0.0.1":
        hallspeak_ip = os.environ.get("HALLSPEAK_IP", DEFAULT_HALLSPEAK_IP)
    rtc_start = (
        os.environ.get("RTC_PORT_START")
        or os.environ.get("MEDIA_RTC_PORT_BASE")
        or env_map.get("MEDIA_RTC_PORT_BASE")
        or DEFAULT_RTC_PORT_START
    )
    workers_str = env_map.get("MEDIA_MAX_WORKERS") or str(laptop_driver.media_max_workers)
    workers_num = int(workers_str) if workers_str.isdigit() else laptop_driver.media_max_workers
    default_rtc_end = str(max(int(rtc_start) + 1, int(rtc_start) + max(1, workers_num) - 1))
    rtc_end = os.environ.get("RTC_PORT_END") or default_rtc_end
    ver = env_map.get("HALLSPEAK_VERSION") or DEFAULT_HALLSPEAK_VERSION

    results: List[CheckItem] = []

    has_docker = bool(shutil.which("docker"))
    has_compose = (
        has_docker
        and subprocess.run(
            ["docker", "compose", "version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
    )
    if has_docker and has_compose:
        if _systemctl_check("is-active", "docker.service") == "active":
            results.append(CheckItem("OK", "Docker Engine & Compose", "docker.service active"))
        else:
            results.append(
                CheckItem("FAIL", "Docker Engine & Compose", "Installed, but docker.service is not active", True)
            )
    else:
        results.append(CheckItem("FAIL", "Docker Engine & Compose", "Not installed (auto-fix runs install.py)", True))

    images_ok = has_docker and all(
        subprocess.run(
            ["docker", "image", "inspect", img],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
        for img in (f"ghcr.io/simon-vajda/hallspeak:{ver}", "caddy:2")
    )
    if images_ok:
        results.append(CheckItem("OK", "Container images", f"hallspeak:{ver} and caddy:2 cached locally"))
    else:
        results.append(CheckItem("FAIL", "Container images", f"hallspeak:{ver} or caddy:2 missing locally", True))

    caddyfile = app_dir / "Caddyfile"
    compose_file = app_dir / "compose.yaml"
    conf_src = bundle_root() / "scripts" / "config"
    expected_caddy = (conf_src / "Caddyfile.kit").read_text(encoding="utf-8").replace("10.10.10.10", hallspeak_ip)
    expected_compose = (conf_src / "compose.yaml").read_text(encoding="utf-8")
    caddy_txt = ""
    if (app_dir / ".env").is_file() and caddyfile.is_file() and compose_file.is_file():
        caddy_txt = caddyfile.read_text(encoding="utf-8", errors="replace")
        compose_txt = compose_file.read_text(encoding="utf-8", errors="replace")
        bundle_synced = not (app_dir / "scripts").is_dir() or bundle_is_synced(app_dir)
        config_matches = (
            env_map.get("HALLSPEAK_STATIC_CONFIG") == "1"
            and env_map.get("PUBLIC_ADDRESS") == hallspeak_ip
            and env_map.get("HOST") == "127.0.0.1"
            and env_map.get("MEDIA_RTC_PORT_BASE") == rtc_start
            and caddy_txt == expected_caddy
            and compose_txt == expected_compose
        )
        if config_matches and bundle_synced:
            results.append(
                CheckItem("OK", "Hallspeak config", f"Pinned to {hallspeak_ip} (synced with repo + Caddy :80/:443)")
            )
        elif not config_matches:
            results.append(
                CheckItem(
                    "FAIL",
                    "Hallspeak config",
                    f"/opt/hallspeak/.env, Caddyfile, or compose.yaml out of sync for {hallspeak_ip}",
                    True,
                )
            )
        else:
            results.append(
                CheckItem(
                    "FAIL",
                    "Hallspeak config",
                    "/opt/hallspeak bundle behind current git checkout (auto-fix syncs files)",
                    True,
                )
            )
    else:
        results.append(CheckItem("FAIL", "Hallspeak config", "/opt/hallspeak stack files missing", True))

    eth_dev = detect_ethernet_device()
    eth_cidrs = list_ipv4_cidrs(eth_dev) if eth_dev else []
    want_cidr = f"{hallspeak_ip}/24"
    has_kit_ip = want_cidr in eth_cidrs

    https_code, _ = probe_local_http("/api/version", https=True)
    http_code, _ = probe_local_http("/api/version", https=False)
    https_ok = 200 <= https_code < 400
    http_ok = 200 <= http_code < 400
    svc_enabled = _systemctl_check("is-enabled", "hallspeak.service") == "enabled"

    lan_stack_ok = True
    if has_kit_ip and https_ok and http_ok:
        lan_https_code, _ = probe_local_http("/api/version", https=True, host=hallspeak_ip)
        lan_http_code, _ = probe_local_http("/api/version", https=False, host=hallspeak_ip)
        lan_stack_ok = (200 <= lan_https_code < 400) and (200 <= lan_http_code < 400)

    caddy_mount_ok = True
    if has_docker and caddy_txt and https_ok:
        mounted = subprocess.run(
            ["docker", "exec", "hallspeak-caddy", "cat", "/etc/caddy/Caddyfile"],
            capture_output=True,
            text=True,
            check=False,
        )
        if mounted.returncode == 0 and mounted.stdout != caddy_txt:
            caddy_mount_ok = False

    if https_ok and http_ok and lan_stack_ok and caddy_mount_ok and svc_enabled:
        target_note = f"{hallspeak_ip} & 127.0.0.1" if has_kit_ip else "127.0.0.1"
        results.append(
            CheckItem("OK", "Hallspeak & Caddy stack", f"Running ({target_note} :443 HTTPS + :80 HTTP responding)")
        )
    elif https_ok and http_ok and (not lan_stack_ok or not caddy_mount_ok):
        results.append(
            CheckItem(
                "FAIL",
                "Hallspeak & Caddy stack",
                f"Stale Caddy container or TLS cert on {hallspeak_ip} (auto-fix recreates stack)",
                True,
            )
        )
    else:
        results.append(
            CheckItem("FAIL", "Hallspeak & Caddy stack", "Stack not responding on :443/:80 or hallspeak.service disabled", True)
        )

    if https_ok:
        _, hdrs = probe_local_http("/admin", https=True)
        loc = hdrs.get("location", "")
        if "/setup" in loc:
            results.append(
                CheckItem("WARN", "Hallspeak admin account", "Not created yet (press [o] to open /admin setup wizard)")
            )
        elif loc:
            results.append(CheckItem("OK", "Hallspeak admin account", f"Created (redirects to {loc})"))

    if not eth_dev:
        results.append(CheckItem("FAIL", "Wired Ethernet", "No Ethernet interface detected"))
    else:
        extra_ips = any(c != want_cidr for c in eth_cidrs)
        carrier_conf = Path("/etc/NetworkManager/conf.d/99-hallspeak-carrier.conf").is_file()

        if has_kit_ip and not extra_ips and carrier_conf:
            results.append(
                CheckItem("OK", "Wired Ethernet", f"{eth_dev} pinned to {hallspeak_ip}/24 (ignore-carrier enabled)")
            )
        elif has_kit_ip and extra_ips:
            results.append(
                CheckItem(
                    "FAIL",
                    "Wired Ethernet",
                    f"Temporary setup IP still bound on {eth_dev} alongside {hallspeak_ip}/24",
                    True,
                )
            )
        else:
            results.append(
                CheckItem("FAIL", "Wired Ethernet", f"{eth_dev} not pinned to {hallspeak_ip}/24 with carrier persistence", True)
            )

    has_ufw = bool(shutil.which("ufw"))
    if os.geteuid() == 0 and has_ufw:
        ufw_out = subprocess.run(["ufw", "status", "verbose"], capture_output=True, text=True, check=False).stdout
        allow_ssh_env: Optional[bool] = None
        if "HALLSPEAK_ALLOW_SSH" in os.environ:
            allow_ssh_env = os.environ["HALLSPEAK_ALLOW_SSH"] == "1"
        if ufw_rules_match_spec(ufw_out, rtc_start, rtc_end, allow_ssh=allow_ssh_env):
            results.append(
                CheckItem(
                    "OK",
                    "UFW firewall",
                    f"Active (80, 443, {rtc_start}-{rtc_end} tcp/udp allowed; incoming denied)",
                )
            )
        else:
            results.append(CheckItem("FAIL", "UFW firewall", "Inactive or rules out of spec", True))
    elif not has_ufw:
        results.append(CheckItem("FAIL", "UFW firewall", "ufw package not installed", True))
    else:
        results.append(CheckItem("INFO", "UFW firewall", "Run as root (sudo) to verify firewall rules"))

    sleep_masked = _systemctl_check("is-enabled", "sleep.target") == "masked"
    nosleep_conf = Path("/etc/systemd/logind.conf.d/99-hallspeak-nosleep.conf").is_file()
    persist_conf = Path("/etc/systemd/journald.conf.d/99-hallspeak-persist.conf").is_file()
    if sleep_masked and nosleep_conf and persist_conf:
        results.append(CheckItem("OK", "Power & journal persistence", "Lid/idle sleep disabled; journald capped at 200M"))
    else:
        results.append(
            CheckItem("FAIL", "Power & journal persistence", "Sleep mask, logind nosleep, or journald cap missing", True)
        )

    desktop_user = resolve_desktop_user()
    if desktop_user is not None:
        admin_dt = desktop_user.home / "Desktop" / "hallspeak-admin.desktop"
        qr_dt = desktop_user.home / "Desktop" / "hallspeak-guest-qr.desktop"
        if os.access(admin_dt, os.X_OK) and os.access(qr_dt, os.X_OK):
            results.append(CheckItem("OK", "Desktop launchers", "Hallspeak Admin and Guest QR Code installed"))
        else:
            results.append(
                CheckItem("FAIL", "Desktop launchers", f"Missing desktop shortcuts in {desktop_user.home}/Desktop", True)
            )

    if _systemctl_check("is-active", "bluetooth.service") == "active":
        results.append(CheckItem("FAIL", "Bluetooth radio", "bluetooth.service is still active", True))
    else:
        results.append(CheckItem("OK", "Bluetooth radio", "Disabled"))

    wifi_radio = "unknown"
    if shutil.which("nmcli"):
        wifi_radio = (
            subprocess.run(["nmcli", "radio", "wifi"], capture_output=True, text=True, check=False).stdout.strip()
            or "unknown"
        )
    if wifi_radio == "disabled":
        results.append(CheckItem("OK", "Laptop Wi-Fi", "DISABLED (locked down for event; press [w] to enable)"))
    else:
        results.append(CheckItem("INFO", "Laptop Wi-Fi", "ENABLED (setup/debug mode; press [w] to lock down for event)"))

    results.extend(laptop_driver.check())
    return results


def _summarize_role(
    category: HardwareCategory,
    model_id: str,
    model_name: str,
    items: List[CheckItem],
    supported_drivers: List[Dict[str, str]],
) -> Dict[str, Any]:
    checks = [item.to_dict() for item in items]
    fails = [c for c in checks if c["status"] == "FAIL"]
    warns = [c for c in checks if c["status"] == "WARN"]
    fixable_items = [c for c in checks if c["fixable"] and c["status"] in ("FAIL", "WARN")]
    unplugged = any(
        c["status"] == "WARN"
        and ("unplugged" in c["detail"].lower() or "no cable link" in c["detail"].lower())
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

    return {
        "category": category,
        "label": CATEGORY_SHORT_LABELS[category],
        "model_id": model_id,
        "model_name": model_name,
        "state": state,
        "fixable": bool(fixable_items),
        "summary": summary,
        "checks": checks,
        "supported_drivers": supported_drivers,
    }


def collect_all_checks(
    registry: Optional[HardwareRegistry] = None,
    *,
    app_dir: Path = DEFAULT_APP_DIR,
) -> Dict[str, Any]:
    reg = registry or HardwareRegistry()
    has_profile = reg.has_saved_profile()
    sel = reg.load_saved_or_default_selection()

    laptop_drv = reg.get_laptop_driver(sel.laptop)
    router_drv = reg.get_router_driver(sel.router)
    wap_drv = reg.get_wap_driver(sel.wap)
    switch_drv = reg.get_switch_driver(sel.switch)

    # Host and switch checks run before router/WAP factory-subnet probes so
    # temporary setup IPs never overlap with check_laptop_role's Ethernet check.
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_laptop = pool.submit(check_laptop_role, laptop_drv, app_dir=app_dir)
        fut_switch = pool.submit(switch_drv.check)
        laptop_items = fut_laptop.result()
        switch_items = fut_switch.result()

    # Router and WAP checks run sequentially after laptop/switch checks so
    # temporary setup routes/IPs on eth_dev never race with each other.
    router_items = router_drv.check()
    wap_items = wap_drv.check()

    items_by_cat: Dict[HardwareCategory, List[CheckItem]] = {
        "laptop": laptop_items,
        "router": router_items,
        "wap": wap_items,
        "switch": switch_items,
    }

    return {
        "has_profile": has_profile,
        "is_root": os.geteuid() == 0,
        "roles": [
            _summarize_role(
                cat,
                sel.get(cat),
                reg.driver_display_name(cat, sel.get(cat)),
                items_by_cat[cat],
                reg.list_drivers(cat),
            )
            for cat in CATEGORIES
        ],
    }


def format_checks_report(data: Dict[str, Any], *, use_color: bool = False) -> Tuple[str, bool]:
    def paint(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if use_color else text

    badge_map = {
        "READY": paint("1;32", "[READY]    "),
        "NEEDS_FIX": paint("1;31", "[NEEDS FIX]"),
        "UNPLUGGED": paint("1;33", "[UNPLUGGED]"),
        "ATTENTION": paint("1;33", "[ATTENTION]"),
    }
    chk_map = {
        "OK": paint("32", "[OK]  "),
        "FAIL": paint("1;31", "[FAIL]"),
        "WARN": paint("33", "[WARN]"),
        "INFO": paint("36", "[INFO]"),
    }

    lines: List[str] = []
    any_fail = False
    for role in data["roles"]:
        if role["state"] == "NEEDS_FIX":
            any_fail = True
        badge = badge_map.get(role["state"], role["state"])
        lines.append(f"{badge} {role['label']:<8} {role['model_name']} [{role['model_id']}]")
        for chk in role["checks"]:
            cbadge = chk_map.get(chk["status"], chk["status"])
            lines.append(f"    {cbadge} {chk['name']:<26} {chk['detail']}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n", any_fail
