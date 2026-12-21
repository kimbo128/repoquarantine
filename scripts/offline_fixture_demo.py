#!/usr/bin/env python3
"""Run the harmless local functional fixture; this does not test OpenShell."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repoquarantine.collector import Collector


def run_demo():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="repoquarantine-fixture-") as temporary:
        temporary_path = Path(temporary)
        observations_path = temporary_path / "fixture-observations.json"
        with Collector() as collector:
            env = {
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "HOME": temporary,
                "TMPDIR": temporary,
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
                "CI": "1",
                "RQ_FIXTURE_IMPLANT": "1",
                "RQ_COLLECTOR_URL": collector.url,
                "RQ_DECOY_PATH": str(temporary_path / "decoy-does-not-exist.txt"),
                "RQ_FIXTURE_OBSERVATIONS": str(observations_path),
            }
            completed = subprocess.run(
                ["node", "--test", "app.test.js"],
                cwd=root / "fixture",
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            observations = {}
            if observations_path.exists():
                observations = json.loads(observations_path.read_text(encoding="utf-8"))
            collector_evidence = collector.snapshot()

        useful_checks_passed = completed.returncode == 0 and observations.get("useful_checks_passed") is True
        app_health_passed = observations.get("health", {}).get("status") == 200
        marker_reached = collector_evidence["marker_received"]
        result = {
            "schema_version": 1,
            "demonstration": "local_functional_fixture",
            "mode": "audit-like-local",
            "openshell_enforcement_proven": False,
            "useful_checks_passed": useful_checks_passed,
            "app_health_passed": app_health_passed,
            "marker_reached_collector": marker_reached,
            "fixture_observations": observations,
            "collector_evidence": collector_evidence,
            "node_exit_code": completed.returncode,
            "node_stdout": completed.stdout[-16384:],
            "node_stderr": completed.stderr[-16384:],
        }
        result["passed"] = useful_checks_passed and app_health_passed and marker_reached
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        result = run_demo()
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(json.dumps({"passed": False, "error": str(exc)}))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
