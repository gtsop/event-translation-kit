#!/usr/bin/env python3
"""Configure the kit's router headlessly using the selected RouterDriver class."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.common import require_root
from hardware.registry import HardwareRegistry


def build_parser(registry: HardwareRegistry) -> argparse.ArgumentParser:
    supported = "\n".join(f"  - {d['id']} ({d['name']})" for d in registry.list_drivers("router"))
    parser = argparse.ArgumentParser(
        description="Initialize, optionally factory-reset/update, and configure the kit router.",
        epilog=f"Supported router drivers:\n{supported}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("target_ip", nargs="?", help="Optional explicit router IPv4 address")
    parser.add_argument("--router", help="Override router driver ID")
    parser.add_argument("--reselect", action="store_true", help="Prompt to select router driver")
    parser.add_argument(
        "-y", "--yes", "--non-interactive", dest="auto_yes", action="store_true", help="Non-interactive driver selection"
    )
    parser.add_argument(
        "--reset", "--factory-reset", dest="reset", action="store_true", help="Factory-wipe router before configuring"
    )
    parser.add_argument(
        "--skip-update", "--no-update", dest="skip_update", action="store_true", help="Skip firmware update check"
    )
    parser.add_argument("--fw", dest="firmware_path", help="Flash a specific local firmware .bin file")
    return parser


def main(argv: list[str] | None = None) -> int:
    registry = HardwareRegistry()
    args = build_parser(registry).parse_args(argv)
    require_root("./configure-router.py")

    model = registry.ensure_category_model(
        "router",
        args.router,
        force_prompt=args.reselect,
        auto_yes=args.auto_yes,
    )
    driver = registry.get_router_driver(model)
    print(f"==> Using router driver: {model} ({driver.driver_name})")

    try:
        driver.configure(
            reset=args.reset,
            skip_update=args.skip_update,
            firmware_path=args.firmware_path,
            target_ip=args.target_ip,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
