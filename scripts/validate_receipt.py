#!/usr/bin/env python3
"""CLI wrapper for deterministic RunReceipt validation."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repoquarantine.receipt import main


if __name__ == "__main__":
    raise SystemExit(main())
