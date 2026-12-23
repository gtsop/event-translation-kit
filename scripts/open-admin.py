#!/usr/bin/env python3
"""Desktop helper: open the Hallspeak admin UI (/admin) in Firefox."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.runtime import run_open_admin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Open the Hallspeak admin UI (/admin) in Firefox.")
    parser.add_argument("--wait", action="store_true", help="Wait briefly for local HTTPS readiness on boot")
    args = parser.parse_args(argv)
    raw_args = sys.argv[1:] if argv is None else argv
    return run_open_admin(str(Path(__file__).resolve()), raw_args, wait=args.wait)


if __name__ == "__main__":
    sys.exit(main())
