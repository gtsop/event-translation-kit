#!/usr/bin/env python3
"""Configure the kit's Wireless Access Point headlessly using the selected WapDriver class."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.common import DEFAULT_ROUTER_IP, DEFAULT_WAP_IP, require_root
from hardware.registry import HardwareRegistry


def build_parser(registry: HardwareRegistry) -> argparse.ArgumentParser:
    supported = "\n".join(f"  - {d['id']} ({d['name']})" for d in registry.list_drivers("wap"))
    parser = argparse.ArgumentParser(
        description="Initialize, optionally factory-reset/update, and configure the kit WAP headlessly.",
        epilog=f"Supported WAP drivers:\n{supported}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("target_ip", nargs="?", help="Optional explicit WAP IPv4 address")
    parser.add_argument("--wap", help="Override WAP driver ID")
    parser.add_argument("--reselect", action="store_true", help="Prompt to select WAP driver")
    parser.add_argument(
        "-y", "--yes", "--non-interactive", dest="auto_yes", action="store_true", help="Non-interactive driver selection"
    )
    parser.add_argument(
        "--reset", "--factory-reset", dest="reset", action="store_true", help="Factory-wipe WAP before configuring"
    )
    parser.add_argument(
        "--skip-update", "--no-update", dest="skip_update", action="store_true", help="Skip firmware update check"
    )
    parser.add_argument("--fw", dest="firmware_path", help="Flash a specific local firmware .bin or .zip file")
    parser.add_argument("--ssid", default="Hallspeak-Audio", help="5 GHz SSID (default: Hallspeak-Audio)")
    parser.add_argument("--channel", type=int, default=36, help="Non-DFS 5 GHz channel (default: 36)")
    parser.add_argument("--htmode", default="40", choices=("20", "40", "80"), help="Channel width MHz (default: 40)")
    parser.add_argument(
        "--txpower", default="high", choices=("high", "middle", "medium", "low"), help="TX power (default: high)"
    )
    parser.add_argument("--ip", dest="final_ip", default=DEFAULT_WAP_IP, help=f"Static LAN IP (default: {DEFAULT_WAP_IP})")
    parser.add_argument("--no-isolation", action="store_true", help="Disable wireless client AP isolation")
    parser.add_argument("--done", "--finish", dest="finish_mode", action="store_true", help="Clear temporary WAP setup IPs")
    parser.add_argument(
        "--browser", "--interactive", dest="browser_mode", action="store_true", help="Add setup subnet for manual browser UI"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    registry = HardwareRegistry()
    args = build_parser(registry).parse_args(argv)
    require_root("./configure-wap.py")

    model = registry.ensure_category_model(
        "wap",
        args.wap,
        force_prompt=args.reselect,
        auto_yes=args.auto_yes,
    )
    driver = registry.get_wap_driver(model)
    print(f"==> Using WAP driver: {model} ({driver.driver_name})")

    try:
        driver.configure(
            reset=args.reset,
            skip_update=args.skip_update,
            firmware_path=args.firmware_path,
            ssid=args.ssid,
            channel=args.channel,
            htmode=args.htmode,
            txpower=args.txpower,
            final_ip=args.final_ip,
            router_ip=DEFAULT_ROUTER_IP,
            isolate=not args.no_isolation,
            browser_mode=args.browser_mode,
            finish_mode=args.finish_mode,
            target_ip=args.target_ip,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
