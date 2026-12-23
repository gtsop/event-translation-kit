#!/usr/bin/env python3
"""Install or repair the base Hallspeak + Caddy + XFCE desktop setup on the kit laptop."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.common import require_root
from hallspeak_kit.laptop_host import run_install


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install or repair the base Hallspeak + Caddy + XFCE desktop setup on the kit laptop.",
    )
    parser.add_argument("--reselect", action="store_true", help="Re-prompt for supported hardware models")
    parser.add_argument(
        "-y", "--yes", "--non-interactive", dest="auto_yes", action="store_true", help="Accept defaults non-interactively"
    )
    parser.add_argument("--laptop", help="Laptop driver ID")
    parser.add_argument("--router", help="Router driver ID")
    parser.add_argument("--wap", help="WAP driver ID")
    parser.add_argument("--switch", help="Switch driver ID")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    require_root("./install.py")
    run_install(
        reselect=args.reselect,
        auto_yes=args.auto_yes,
        overrides={
            "laptop": args.laptop,
            "router": args.router,
            "wap": args.wap,
            "switch": args.switch,
        },
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
