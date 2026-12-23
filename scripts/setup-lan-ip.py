#!/usr/bin/env python3
"""Add or clear temporary setup IPv4 addresses on the laptop Ethernet port."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.network import run_setup_lan_ip


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) > 2:
        print("Error: too many arguments (try --help).", file=sys.stderr)
        return 1
    cmd = args[0] if args else "status"
    extra = args[1] if len(args) > 1 else None
    return run_setup_lan_ip(cmd, extra, prog_name=sys.argv[0])


if __name__ == "__main__":
    sys.exit(main())
