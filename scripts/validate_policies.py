#!/usr/bin/env python3
"""Offline structural checks; live OpenShell lint remains mandatory."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repoquarantine.openshell_policy import PolicyValidationError, validate_policy_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policies", nargs="+")
    args = parser.parse_args()
    try:
        for policy in args.policies:
            validate_policy_file(policy)
            print(f"offline structure valid (not live-linted): {policy}")
    except (OSError, PolicyValidationError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
