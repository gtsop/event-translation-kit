#!/usr/bin/env python3
"""Configure or display port/power labeling for the kit's Ethernet SwitchDriver class."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hardware.registry import HardwareRegistry


def build_parser(registry: HardwareRegistry) -> argparse.ArgumentParser:
    supported = "\n".join(f"  - {d['id']} ({d['name']})" for d in registry.list_drivers("switch"))
    parser = argparse.ArgumentParser(
        description="Configure a managed switch or display/confirm physical port and power labels.",
        epilog=f"Supported switch drivers:\n{supported}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--switch", help="Override switch driver ID")
    parser.add_argument("--reselect", action="store_true", help="Prompt to select switch driver")
    parser.add_argument(
        "-y", "--yes", "--non-interactive", dest="auto_yes", action="store_true", help="Non-interactive driver selection"
    )
    parser.add_argument(
        "--confirm", "--interactive", dest="interactive", action="store_true", help="Prompt to mark labels verified"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    registry = HardwareRegistry()
    args = build_parser(registry).parse_args(argv)

    model = registry.ensure_category_model(
        "switch",
        args.switch,
        force_prompt=args.reselect,
        auto_yes=args.auto_yes,
    )
    driver = registry.get_switch_driver(model)
    driver.configure(interactive=args.interactive)
    return 0


if __name__ == "__main__":
    sys.exit(main())
