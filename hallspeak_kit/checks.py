"""Live compliance and health checks across Laptop, Router, WAP, and Switch."""

from __future__ import annotations

import http.client
import os
import re
import shutil
import ssl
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
    DEFAULT_RTC_PORT_END,
    DEFAULT_RTC_PORT_START,
    read_env_file,
    resolve_desktop_user,
)


def _probe_local_http(https: bool, path: str, timeout: float = 2.0) -> Tuple[int, Dict[str, str]]:
    try:
        if https:
            ctx = ssl._create_unverified_context()
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                "127.0.0.1", 443, timeout=timeout, context=ctx
            )
        else:
            conn = http.client.HTTPConnection("127.0.0.1", 80, timeout=timeout)
        try:
            conn.request("GET" if path == "/api/version" else "HEAD", path)
            resp = conn.getresponse()
            resp.read()
            headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, headers
        finally:
            conn.close()
    except Exception:
        return 0, {}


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
    """Run host appliance checks plus model-specific ``LaptopDriver.check()``."""
    hallspeak_ip = os.environ.get("HALLSPEAK_IP", DEFAULT_HALLSPEAK_IP)
    rtc_start = os.environ.get("RTC_PORT_START", DEFAULT_RTC_PORT_START)
    rtc_end = os.environ.get("RTC_PORT_END", DEFAULT_RTC_PORT_END)
    results: List[CheckItem] = []

    # 1. Docker Engine & Compose
    has_docker = bool(shutil.which("docker"))
    has_compose = False
    if has_docker:
        comp = subprocess.run(
            ["docker", "compose", "version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        has_compose = comp.returncode == 0

    if has_docker and has_compose:
        if _systemctl_check("is-active", "docker.service") == "active":
            results.append(CheckItem("OK", "Docker Engine & Compose", "docker.service active", False))
        else:
            results.append(
                CheckItem("FAIL", "Docker Engine & Compose", "Installed, but docker.service is not active", True)
            )
    else:
        results.append(
            CheckItem("FAIL", "Docker Engine & Compose", "Not installed (auto-fix runs install.py)", True)
        )

    # 2. Container images cached
    env_map = read_env_file(app_dir / ".env")
    ver = env_map.get("HALLSPEAK_VERSION") or DEFAULT_HALLSPEAK_VERSION
    images_ok = False
    if has_docker:
        img1 = subprocess.run(
            ["docker", "image", "inspect", f"ghcr.io/simon-vajda/hallspeak:{ver}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        img2 = subprocess.run(
            ["docker", "image", "inspect", "caddy:2"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        images_ok = img1.returncode == 0 and img2.returncode == 0

    if images_ok:
        results.append(CheckItem("OK", "Container images", f"hallspeak:{ver} and caddy:2 cached locally", False))
    else:
        results.append(CheckItem("FAIL", "Container images", f"hallspeak:{ver} or caddy:2 missing locally", True))

    # 3. Static kit configuration in /opt/hallspeak
    caddyfile = app_dir / "Caddyfile"
    compose_file = app_dir / "compose.yaml"
    if (app_dir / ".env").is_file() and caddyfile.is_file() and compose_file.is_file():
        caddy_txt = caddyfile.read_text(encoding="utf-8", errors="replace")
        if (
            env_map.get("HALLSPEAK_STATIC_CONFIG") == "1"
            and env_map.get("PUBLIC_ADDRESS") == hallspeak_ip
            and env_map.get("HOST") == "127.0.0.1"
            and f"https://{hallspeak_ip}" in caddy_txt
        ):
            results.append(
                CheckItem(
                    "OK",
                    "Hallspeak config",
                    f"Pinned to {hallspeak_ip} (loopback backend + Caddy :80/:443)",
                    False,
                )
            )
        else:
            results.append(
                CheckItem(
                    "FAIL",
                    "Hallspeak config",
                    f"/opt/hallspeak/.env or Caddyfile not hardened for {hallspeak_ip}",
                    True,
                )
            )
    else:
        results.append(CheckItem("FAIL", "Hallspeak config", "/opt/hallspeak stack files missing", True))

    # 4. Running containers & HTTP/HTTPS readiness
    https_code, _ = _probe_local_http(True, "/api/version")
    http_code, _ = _probe_local_http(False, "/api/version")
    https_ok = 200 <= https_code < 400
    http_ok = 200 <= http_code < 400
    svc_enabled = _systemctl_check("is-enabled", "hallspeak.service") == "enabled"

    if https_ok and http_ok and svc_enabled:
        results.append(
            CheckItem(
                "OK",
                "Hallspeak & Caddy stack",
                "Running (:443 HTTPS + :80 HTTP responding, boot-enabled)",
                False,
            )
        )
    else:
        results.append(
            CheckItem(
                "FAIL",
                "Hallspeak & Caddy stack",
                "Stack not responding on :443/:80 or hallspeak.service disabled",
                True,
            )
        )

    # 5. First-run Hallspeak admin account check
    if https_ok:
        _, hdrs = _probe_local_http(True, "/admin")
        loc = hdrs.get("location", "")
        if "/setup" in loc:
            results.append(
                CheckItem(
                    "WARN",
                    "Hallspeak admin account",
                    "Not created yet (press [o] to open /admin setup wizard)",
                    False,
                )
            )
        elif loc:
            results.append(CheckItem("OK", "Hallspeak admin account", f"Created (redirects to {loc})", False))

    # 6. Wired Ethernet static IP + carrier persistence
    eth_dev = detect_ethernet_device()
    if not eth_dev:
        results.append(CheckItem("FAIL", "Wired Ethernet", "No Ethernet interface detected", False))
    else:
        cidrs = list_ipv4_cidrs(eth_dev)
        want_cidr = f"{hallspeak_ip}/24"
        has_kit_ip = want_cidr in cidrs
        extra_ips = any(c != want_cidr for c in cidrs)
        carrier_conf = Path("/etc/NetworkManager/conf.d/99-hallspeak-carrier.conf").is_file()

        if has_kit_ip and not extra_ips and carrier_conf:
            results.append(
                CheckItem(
                    "OK",
                    "Wired Ethernet",
                    f"{eth_dev} pinned to {hallspeak_ip}/24 (ignore-carrier enabled)",
                    False,
                )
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
                CheckItem(
                    "FAIL",
                    "Wired Ethernet",
                    f"{eth_dev} not pinned to {hallspeak_ip}/24 with carrier persistence",
                    True,
                )
            )

    # 7. UFW firewall
    has_ufw = bool(shutil.which("ufw"))
    if os.geteuid() == 0 and has_ufw:
        ufw_out = subprocess.run(["ufw", "status", "verbose"], capture_output=True, text=True, check=False).stdout
        rules_ok = (
            "Status: active" in ufw_out
            and "Default: deny (incoming), allow (outgoing)" in ufw_out
            and bool(re.search(r"^80/tcp\s+ALLOW IN", ufw_out, re.MULTILINE))
            and bool(re.search(r"^443/tcp\s+ALLOW IN", ufw_out, re.MULTILINE))
            and bool(re.search(rf"^{re.escape(rtc_start)}:{re.escape(rtc_end)}/tcp\s+ALLOW IN", ufw_out, re.MULTILINE))
            and bool(re.search(rf"^{re.escape(rtc_start)}:{re.escape(rtc_end)}/udp\s+ALLOW IN", ufw_out, re.MULTILINE))
        )
        if rules_ok:
            results.append(
                CheckItem(
                    "OK",
                    "UFW firewall",
                    f"Active (80, 443, {rtc_start}-{rtc_end} tcp/udp allowed; incoming denied)",
                    False,
                )
            )
        else:
            results.append(CheckItem("FAIL", "UFW firewall", "Inactive or rules out of spec", True))
    elif not has_ufw:
        results.append(CheckItem("FAIL", "UFW firewall", "ufw package not installed", True))
    else:
        results.append(CheckItem("INFO", "UFW firewall", "Run as root (sudo) to verify firewall rules", False))

    # 8. Suspend mask & persistent journald
    sleep_masked = _systemctl_check("is-enabled", "sleep.target") == "masked"
    nosleep_conf = Path("/etc/systemd/logind.conf.d/99-hallspeak-nosleep.conf").is_file()
    persist_conf = Path("/etc/systemd/journald.conf.d/99-hallspeak-persist.conf").is_file()
    if sleep_masked and nosleep_conf and persist_conf:
        results.append(
            CheckItem("OK", "Power & journal persistence", "Lid/idle sleep disabled; journald capped at 200M", False)
        )
    else:
        results.append(
            CheckItem(
                "FAIL",
                "Power & journal persistence",
                "Sleep mask, logind nosleep, or journald cap missing",
                True,
            )
        )

    # 9. Desktop shortcuts
    desktop_user = resolve_desktop_user()
    if desktop_user is not None:
        admin_dt = desktop_user.home / "Desktop" / "hallspeak-admin.desktop"
        qr_dt = desktop_user.home / "Desktop" / "hallspeak-guest-qr.desktop"
        if os.access(admin_dt, os.X_OK) and os.access(qr_dt, os.X_OK):
            results.append(
                CheckItem("OK", "Desktop launchers", "Hallspeak Admin and Guest QR Code installed", False)
            )
        else:
            results.append(
                CheckItem(
                    "FAIL",
                    "Desktop launchers",
                    f"Missing desktop shortcuts in {desktop_user.home}/Desktop",
                    True,
                )
            )

    # 10. Bluetooth & Wi-Fi state
    if _systemctl_check("is-active", "bluetooth.service") == "active":
        results.append(CheckItem("FAIL", "Bluetooth radio", "bluetooth.service is still active", True))
    else:
        results.append(CheckItem("OK", "Bluetooth radio", "Disabled", False))

    wifi_radio = "unknown"
    if shutil.which("nmcli"):
        wifi_radio = (
            subprocess.run(["nmcli", "radio", "wifi"], capture_output=True, text=True, check=False).stdout.strip()
            or "unknown"
        )
    if wifi_radio == "disabled":
        results.append(
            CheckItem("OK", "Laptop Wi-Fi", "DISABLED (locked down for event; press [w] to enable)", False)
        )
    else:
        results.append(
            CheckItem("INFO", "Laptop Wi-Fi", "ENABLED (setup/debug mode; press [w] to lock down for event)", False)
        )

    # 11. Model-specific laptop driver checks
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
    """Run all four role checks and return structured status metadata."""
    reg = registry or HardwareRegistry()
    has_profile = reg.has_saved_profile()
    sel = reg.load_saved_or_default_selection()

    laptop_drv = reg.get_laptop_driver(sel.laptop)
    router_drv = reg.get_router_driver(sel.router)
    wap_drv = reg.get_wap_driver(sel.wap)
    switch_drv = reg.get_switch_driver(sel.switch)

    # Run host + switch checks first so router/WAP temporary factory-subnet probes
    # never overlap with check_laptop_role's Ethernet IP check.
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_laptop = pool.submit(check_laptop_role, laptop_drv, app_dir=app_dir)
        fut_switch = pool.submit(switch_drv.check)
        laptop_items = fut_laptop.result()
        switch_items = fut_switch.result()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_router = pool.submit(router_drv.check)
        fut_wap = pool.submit(wap_drv.check)
        router_items = fut_router.result()
        wap_items = fut_wap.result()

    items_by_cat: Dict[HardwareCategory, List[CheckItem]] = {
        "laptop": laptop_items,
        "router": router_items,
        "wap": wap_items,
        "switch": switch_items,
    }

    roles: List[Dict[str, Any]] = []
    for cat in CATEGORIES:
        mid = sel.get(cat)
        mname = reg.driver_display_name(cat, mid)
        roles.append(
            _summarize_role(
                cat,
                mid,
                mname,
                items_by_cat[cat],
                reg.list_drivers(cat),
            )
        )

    return {
        "has_profile": has_profile,
        "is_root": os.geteuid() == 0,
        "roles": roles,
    }


def format_checks_report(data: Dict[str, Any], *, use_color: bool = False) -> Tuple[str, bool]:
    """Format ``collect_all_checks`` output as a human-readable report."""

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
