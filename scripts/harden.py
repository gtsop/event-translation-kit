#!/usr/bin/env python3
"""Configure or repair the kit laptop for field operation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.common import add_hardware_override_args, require_root
from hallspeak_kit.laptop_host import run_harden


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Configure or repair the kit laptop for field operation.")
    add_hardware_override_args(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    require_root("./harden.py")
    run_harden(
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
