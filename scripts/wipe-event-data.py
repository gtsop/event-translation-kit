#!/usr/bin/env python3
"""Wipe Hallspeak state (SQLite DB + admin credentials) while keeping Docker images cached."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.common import require_root
from hallspeak_kit.runtime import run_wipe_event_data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Wipe /opt/hallspeak/data (SQLite DB + admin credentials) while keeping Docker images cached.",
    )
    parser.parse_args(argv)
    require_root(sys.argv[0])
    return run_wipe_event_data()


if __name__ == "__main__":
    sys.exit(main())
