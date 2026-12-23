#!/usr/bin/env python3
"""Collect evidence after a laptop kernel panic / freeze and arm persistent journald."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.common import require_root
from hallspeak_kit.runtime import run_debug_crash


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Arm persistent journald and collect kernel/hardware crash evidence.",
    )
    parser.add_argument("--setup-only", action="store_true", help="Only ensure persistent journal is enabled")
    parser.add_argument("--laptop", help="Override laptop driver ID")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    require_root(sys.argv[0])
    return run_debug_crash(setup_only=args.setup_only, cli_laptop=args.laptop, prog_name=sys.argv[0])


if __name__ == "__main__":
    sys.exit(main())
