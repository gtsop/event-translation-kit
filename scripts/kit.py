#!/usr/bin/env python3
"""Interactive Hallspeak Kit TUI: live status dashboard + automated setup/fix orchestrator."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.checks import collect_all_checks, format_checks_report
from hallspeak_kit.common import require_root
from hallspeak_kit.tui import launch_tui
from hardware.registry import HardwareRegistry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Hallspeak Kit setup & live compliance dashboard.",
    )
    parser.add_argument("positional_mode", nargs="?", choices=["status"], help=argparse.SUPPRESS)
    parser.add_argument("-c", "--check", action="store_true", help="Print non-interactive status report")
    parser.add_argument("--json", action="store_true", help="Emit raw status JSON")
    parser.add_argument("--select-only", action="store_true", help="Select and save hardware models only")
    parser.add_argument("--no-sudo", action="store_true", help="Run TUI read-only without sudo elevation")
    parser.add_argument(
        "-y", "--yes", "--non-interactive", dest="auto_yes", action="store_true", help="Non-interactive defaults"
    )
    parser.add_argument("--laptop", help="Laptop driver ID")
    parser.add_argument("--router", help="Router driver ID")
    parser.add_argument("--wap", help="WAP driver ID")
    parser.add_argument("--switch", help="Switch driver ID")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    registry = HardwareRegistry()

    if args.select_only:
        require_root(f"{sys.argv[0]} --select-only ...")
        all_explicit = bool(args.laptop and args.router and args.wap and args.switch)
        registry.ensure_selection(
            force_prompt=not all_explicit,
            auto_yes=args.auto_yes,
            overrides={
                "laptop": args.laptop,
                "router": args.router,
                "wap": args.wap,
                "switch": args.switch,
            },
        )
        return 0

    if args.json:
        print(json.dumps(collect_all_checks(registry), indent=2))
        return 0

    if args.check or args.positional_mode == "status":
        data = collect_all_checks(registry)
        report, any_fail = format_checks_report(data, use_color=sys.stdout.isatty())
        sys.stdout.write(report)
        return 1 if any_fail else 0

    if os.geteuid() != 0 and not args.no_sudo and shutil.which("sudo"):
        os.execvp("sudo", ["sudo", "-E", sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]])

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print(
            f"Error: interactive TUI requires a terminal (TTY). Use '{sys.argv[0]} --check' for non-interactive output.",
            file=sys.stderr,
        )
        return 1

    return launch_tui()


if __name__ == "__main__":
    sys.exit(main())
