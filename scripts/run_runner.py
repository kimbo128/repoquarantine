#!/usr/bin/env python3
"""CLI wrapper for the deterministic runner."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repoquarantine.runner import main


if __name__ == "__main__":
    raise SystemExit(main())
