#!/usr/bin/env python3
"""Validate an exported evidence bundle as data; never execute runbook content."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repoquarantine.evidence import EvidenceValidationError, validate_bundle
from repoquarantine.runbook import ValidationError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args(argv)
    try:
        summary = validate_bundle(args.bundle)
    except (EvidenceValidationError, ValidationError, OSError, ValueError) as exc:
        parser.exit(1, f"evidence validation failed: {exc}\n")
    json.dump(summary, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
