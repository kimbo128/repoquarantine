#!/usr/bin/env python3
"""Validate a runbook without executing any of its content."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repoquarantine.runbook import ValidationError, load_json, validate_runbook


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runbook")
    args = parser.parse_args()
    try:
        runbook = validate_runbook(load_json(args.runbook))
    except ValidationError as exc:
        parser.exit(1, f"invalid runbook:\n{exc}\n")
    print(f"valid runbook: schema_version=1, commit={runbook['repository']['commit']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
