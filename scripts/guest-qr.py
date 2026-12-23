#!/usr/bin/env python3
"""Desktop helper: prompt for Event PIN and generate a printable plain-HTTP guest QR code."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.runtime import run_guest_qr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ask for the Event PIN and create a printable guest QR code on Desktop.",
    )
    parser.parse_args(argv)
    raw_args = sys.argv[1:] if argv is None else argv
    return run_guest_qr(str(Path(__file__).resolve()), raw_args)


if __name__ == "__main__":
    sys.exit(main())
