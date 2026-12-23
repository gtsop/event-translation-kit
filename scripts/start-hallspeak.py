#!/usr/bin/env python3
"""Boot entrypoint invoked by hallspeak.service to converge and launch Docker Compose."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hallspeak_kit.runtime import run_start_hallspeak


def main() -> int:
    return run_start_hallspeak()


if __name__ == "__main__":
    sys.exit(main())
