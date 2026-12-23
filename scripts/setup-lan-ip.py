#!/usr/bin/env python3
"""Add or clear temporary setup IPv4 addresses on the laptop Ethernet port."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.network import run_setup_lan_ip


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Add or clear temporary factory-subnet IPv4 addresses on the laptop Ethernet port.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--router", dest="flag_mode", action="store_const", const="router", help="Add router factory subnet")
    group.add_argument("--wap", "--ap", dest="flag_mode", action="store_const", const="wap", help="Add WAP factory subnet")
    group.add_argument("--reset", "--clear", dest="flag_mode", action="store_const", const="reset", help="Clear temporary setup IPs")
    parser.add_argument(
        "target",
        nargs="?",
        help="router | wap | reset | status | <IP/MASK>",
    )
    parser.add_argument(
        "extra",
        nargs="?",
        help="Optional driver ID or target IPv4 to ping",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.flag_mode:
        cmd = args.flag_mode
        extra = args.target
        if args.extra is not None:
            print("Error: unexpected extra positional argument.", file=sys.stderr)
            return 1
    else:
        cmd = args.target or "status"
        extra = args.extra
    return run_setup_lan_ip(cmd, extra, prog_name=sys.argv[0])


if __name__ == "__main__":
    sys.exit(main())
