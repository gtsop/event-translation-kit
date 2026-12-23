#!/usr/bin/env python3
"""Toggle laptop Wi-Fi on (for debugging/updates) or off (for event lockdown)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.network import run_wifi_debug


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Toggle laptop Wi-Fi on (for debugging) or off (for event lockdown) without breaking 10.10.10.10 on Ethernet.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--on", dest="flag_mode", action="store_const", const="on", help="Unblock and enable Wi-Fi")
    group.add_argument(
        "--off", "--lock", dest="flag_mode", action="store_const", const="off", help="Disable and rfkill-block Wi-Fi"
    )
    group.add_argument("--status", dest="flag_mode", action="store_const", const="status", help="Show Wi-Fi and route state")
    parser.add_argument(
        "mode",
        nargs="?",
        choices=("on", "off", "lock", "status"),
        help="on | off | status (default: on)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.flag_mode and args.mode:
        print("Error: specify mode either as a flag or positional argument, not both.", file=sys.stderr)
        return 1
    chosen = args.flag_mode or args.mode or "on"
    if chosen == "lock":
        chosen = "off"
    return run_wifi_debug(chosen, prog_name=sys.argv[0])


if __name__ == "__main__":
    sys.exit(main())
