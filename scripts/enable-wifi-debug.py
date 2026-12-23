#!/usr/bin/env python3
"""Toggle laptop Wi-Fi on (for debugging/updates) or off (for event lockdown)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.network import run_wifi_debug


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    raw = args[0] if args else "on"
    if len(args) > 1:
        print("Error: unexpected extra arguments (use: on | --off | status).", file=sys.stderr)
        return 1
    if raw in ("-h", "--help"):
        print(
            "Toggle laptop Wi-Fi on (for debugging) or off (for event lockdown) without breaking 10.10.10.10 on Ethernet.\n"
            f"Usage:\n"
            f"  sudo {sys.argv[0]}          # unblock & enable Wi-Fi\n"
            f"  sudo {sys.argv[0]} --off    # disable & rfkill-block Wi-Fi for events\n"
            f"  sudo {sys.argv[0]} status   # show current Wi-Fi / route state"
        )
        return 0
    if raw in ("on", "--on"):
        return run_wifi_debug("on", prog_name=sys.argv[0])
    if raw in ("off", "--off", "--lock", "lock"):
        return run_wifi_debug("off", prog_name=sys.argv[0])
    if raw in ("status", "--status"):
        return run_wifi_debug("status", prog_name=sys.argv[0])
    print(f"Unknown argument: {raw} (use: on | --off | status)", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
