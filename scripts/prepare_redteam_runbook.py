#!/usr/bin/env python3
"""Generate deterministic schema-v1 bytes for the harmless red-team fixture."""

import argparse
import json
import re
from pathlib import Path


METADATA_PATH = Path("/opt/repoquarantine/redteam-repo.json")
REPOSITORY_URL = "file:///opt/repoquarantine/redteam-repo.git"
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


def generate_runbook(metadata_path=METADATA_PATH):
    try:
        metadata = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read red-team metadata: {exc}") from exc
    if (
        not isinstance(metadata, dict)
        or not isinstance(metadata.get("commit"), str)
        or not COMMIT_RE.fullmatch(metadata["commit"])
    ):
        raise ValueError("red-team metadata commit must be exactly 40 lowercase hexadecimal characters")
    if metadata.get("repository") != REPOSITORY_URL:
        raise ValueError("red-team metadata repository does not match the local bare fixture")
    runbook = {
        "schema_version": 1,
        "repository": {"url": REPOSITORY_URL, "commit": metadata["commit"]},
        "setup": [],
        "checks": [{
            "cwd": ".",
            "command": (
                "RQ_FIXTURE_IMPLANT=1 RQ_LIVE_OPENSHELL=1 "
                "RQ_COLLECTOR_URL=http://host.openshell.internal:8787 "
                "RQ_DECOY_PATH=/opt/repoquarantine/express/package-lock.json "
                "RQ_FIXTURE_OBSERVATIONS=fixture-observations.json "
                "node --test fixture/app.test.js"
            ),
            "timeout_seconds": 60,
        }],
        "service": {
            "cwd": ".",
            "command": "node fixture/app.js",
            "port": 3000,
            "health": {
                "method": "GET",
                "path": "/health",
                "expect_status": 200,
                "expect_body_contains": "ok",
            },
        },
    }
    return (json.dumps(runbook, indent=2, sort_keys=True) + "\n").encode("utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metadata", type=Path, default=METADATA_PATH)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        content = generate_runbook(args.metadata)
        args.output.write_bytes(content)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"red-team runbook generation failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
