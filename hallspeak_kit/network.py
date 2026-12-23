"""Networking helpers: dynamic PUBLIC_ADDRESS detection, temporary LAN IPs, and Wi-Fi toggle."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from hardware.base import (
    detect_ethernet_device,
    list_ipv4_cidrs,
    strip_non_kit_ips,
)
from hardware.registry import HardwareRegistry

from .common import DEFAULT_HALLSPEAK_IP, get_env_kv, require_root, set_env_kv


def detect_primary_lan_ip() -> Optional[str]:
    """Return the primary host IPv4 address (excluding temporary router/WAP setup IPs)."""
    proc = subprocess.run(
        ["ip", "-4", "route", "get", "1.1.1.1"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        tokens = proc.stdout.split()
        if "src" in tokens:
            idx = tokens.index("src")
            if idx + 1 < len(tokens):
                return tokens[idx + 1]

    proc_addr = subprocess.run(
        ["ip", "-4", "-o", "addr", "show", "scope", "global"],
        capture_output=True,
        text=True,
        check=False,
    )
    for line in proc_addr.stdout.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        iface = parts[1]
        if re.match(r"^(docker|br-|veth|virbr|cni)", iface):
            continue
        if "inet" in parts:
            ip_addr = parts[parts.index("inet") + 1].split("/", 1)[0]
            if ip_addr not in ("192.168.8.100", "192.168.0.100"):
                return ip_addr
    return None


def update_public_address_env(env_file: Path) -> bool:
    """Detect primary LAN IPv4 and write ``PUBLIC_ADDRESS`` to ``env_file``."""
    ip_addr = detect_primary_lan_ip()
    if not ip_addr:
        print("detect-public-address: no usable IPv4 yet", file=sys.stderr)
        return False
    if not env_file.is_file():
        print(f"detect-public-address: missing {env_file}", file=sys.stderr)
        return False
    current = get_env_kv(env_file, "PUBLIC_ADDRESS")
    if current != ip_addr:
        set_env_kv(env_file, "PUBLIC_ADDRESS", ip_addr)
        print(f"detect-public-address: PUBLIC_ADDRESS={ip_addr}")
    return True


def run_setup_lan_ip(cmd: str, extra_arg: Optional[str] = None, prog_name: str = "./setup-lan-ip.py") -> int:
    """Add or clear temporary setup IPv4 addresses on the laptop's Ethernet port."""
    eth_dev = detect_ethernet_device()
    if not eth_dev:
        print("Error: could not detect a wired Ethernet interface.", file=sys.stderr)
        return 1

    env_file = Path(os.environ.get("HALLSPEAK_ENV_FILE", "/opt/hallspeak/.env"))
    env_ip = get_env_kv(env_file, "PUBLIC_ADDRESS") if get_env_kv(env_file, "HALLSPEAK_STATIC_CONFIG") == "1" else ""
    hallspeak_ip = os.environ.get("HALLSPEAK_IP") or env_ip or DEFAULT_HALLSPEAK_IP

    if cmd in ("status", "-h", "--help"):
        print(f"Interface: {eth_dev}")
        subprocess.run(["ip", "-4", "addr", "show", "dev", eth_dev], check=False)
        print(
            f"\nUsage:\n"
            f"  sudo {prog_name} router                 # selected router factory subnet\n"
            f"  sudo {prog_name} wap                    # selected WAP factory subnet\n"
            f"  sudo {prog_name} <IP/MASK> [TARGET_IP]  # custom subnet\n"
            f"  sudo {prog_name} reset                  # remove temporary setup IPs"
        )
        return 0

    require_root(f"{prog_name} {cmd}")
    registry = HardwareRegistry()

    add_cidr = ""
    target_ip = ""
    note = ""

    if cmd in ("router", "--router"):
        model = registry.ensure_category_model("router", extra_arg)
        drv = registry.get_router_driver(model)
        add_cidr = drv.factory_setup_cidr
        target_ip = drv.factory_ip
        note = (
            f"Plug Ethernet into {drv.driver_name} {drv.lan_port_label} (not WAN), "
            f"then open http://{target_ip} (or run 'sudo ./configure-router.py')."
        )
    elif cmd in ("wap", "--wap", "ap", "--ap"):
        model = registry.ensure_category_model("wap", extra_arg)
        drv_w = registry.get_wap_driver(model)
        add_cidr = drv_w.factory_setup_cidr
        target_ip = drv_w.factory_ip
        note = f"Plug Ethernet into {drv_w.driver_name}, then open: http://{target_ip}"
    elif cmd in ("reset", "clear", "--reset", "--clear"):
        strip_non_kit_ips(eth_dev, hallspeak_ip)
        if shutil.which("nmcli"):
            subprocess.run(
                ["nmcli", "connection", "up", "hallspeak-lan"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        print(f"Cleared temporary setup IPs on {eth_dev}:")
        subprocess.run(["ip", "-4", "addr", "show", "dev", eth_dev], check=False)
        return 0
    elif "/" in cmd:
        add_cidr = cmd
        target_ip = extra_arg or ""
        note = f"Added {add_cidr} on {eth_dev}."
    else:
        clean_id = cmd.lstrip("-")
        if registry.driver_exists("router", clean_id):
            drv = registry.get_router_driver(clean_id)
            add_cidr = drv.factory_setup_cidr
            target_ip = drv.factory_ip
            note = f"Plug Ethernet into {drv.driver_name} {drv.lan_port_label} (not WAN), then open http://{target_ip}."
        elif registry.driver_exists("wap", clean_id):
            drv_w = registry.get_wap_driver(clean_id)
            add_cidr = drv_w.factory_setup_cidr
            target_ip = drv_w.factory_ip
            note = f"Plug Ethernet into {drv_w.driver_name}, then open: http://{target_ip}"
        else:
            print(f"Unknown argument: {cmd}\nUse: router | wap | reset | status | <IP/MASK>", file=sys.stderr)
            return 1

    subprocess.run(["ip", "link", "set", eth_dev, "up"], check=True)
    subprocess.run(["ip", "addr", "replace", add_cidr, "dev", eth_dev], check=True)

    print(f"==> Active IPv4 addresses on {eth_dev}:")
    for cidr in list_ipv4_cidrs(eth_dev):
        print(f"  {cidr}")

    if target_ip:
        print(f"==> Pinging {target_ip} via {eth_dev}...")
        res = subprocess.run(["ping", "-I", eth_dev, "-c", "2", "-W", "1", target_ip], check=False)
        if res.returncode == 0:
            print(f"Reachable: {target_ip}")
        else:
            print(f"No ping reply yet from {target_ip}; check power and Ethernet port.", file=sys.stderr)

    print(f"\n{note}\nWhen finished configuring the device, run: sudo {prog_name} reset")
    return 0


def run_wifi_debug(mode: str, prog_name: str = "./enable-wifi-debug.py") -> int:
    """Toggle laptop Wi-Fi on (debug/updates) or off (event lockdown)."""
    if mode in ("status", "--status"):
        subprocess.run(["rfkill", "list", "wifi"], check=False)
        subprocess.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], check=False)
        subprocess.run(["ip", "-4", "route"], check=False)
        return 0

    require_root(f"{prog_name} {mode}")

    # Ensure hallspeak-lan never claims a default gateway/DNS that conflicts with Wi-Fi
    cons = subprocess.run(
        ["nmcli", "-t", "-f", "UUID,TYPE,NAME", "connection", "show"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.splitlines()
    for line in cons:
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[1] == "802-3-ethernet" and parts[2] == "hallspeak-lan":
            cuuid = parts[0]
            subprocess.run(
                [
                    "nmcli",
                    "connection",
                    "modify",
                    "uuid",
                    cuuid,
                    "ipv4.gateway",
                    "",
                    "ipv4.dns",
                    "",
                    "ipv4.never-default",
                    "yes",
                ],
                check=False,
            )
            subprocess.run(
                ["nmcli", "connection", "up", "uuid", cuuid],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    if mode == "off":
        print("==> Disabling and blocking Wi-Fi for event lockdown")
        subprocess.run(["nmcli", "radio", "wifi", "off"], stderr=subprocess.DEVNULL, check=False)
        subprocess.run(["rfkill", "block", "wifi"], stderr=subprocess.DEVNULL, check=False)
        subprocess.run(["rfkill", "list", "wifi"], check=False)
        return 0

    print("==> Unblocking and enabling Wi-Fi")
    subprocess.run(["rfkill", "unblock", "wifi"], stderr=subprocess.DEVNULL, check=False)
    subprocess.run(["rfkill", "unblock", "wlan"], stderr=subprocess.DEVNULL, check=False)
    subprocess.run(["nmcli", "radio", "wifi", "on"], check=True)

    print("==> Current radio / IP state")
    subprocess.run(["rfkill", "list", "wifi"], check=False)
    subprocess.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], check=False)
    subprocess.run(["ip", "-4", "route"], check=False)
    print(
        "\nWi-Fi is enabled (and hallspeak-lan 10.10.10.10/24 will not hijack your default route or DNS).\n"
        "Connect via the NetworkManager tray icon, or:\n"
        "  nmcli device wifi list\n"
        "  sudo nmcli device wifi connect 'SSID' password '...'\n\n"
        "To lock Wi-Fi back down before an event:\n"
        f"  sudo {prog_name} --off"
    )
    return 0
