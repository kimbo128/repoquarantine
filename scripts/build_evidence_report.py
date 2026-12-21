#!/usr/bin/env python3
"""Build a deterministic, self-contained HTML evidence bundle without executing it."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repoquarantine.evidence import EvidenceValidationError, build_bundle
from repoquarantine.runbook import ValidationError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--express-dir", type=Path, required=True)
    parser.add_argument("--redteam-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        summary = build_bundle(args.express_dir, args.redteam_dir, args.output_dir)
    except (EvidenceValidationError, ValidationError, OSError, ValueError) as exc:
        parser.exit(1, f"evidence export failed: {exc}\n")
    json.dump(summary, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
