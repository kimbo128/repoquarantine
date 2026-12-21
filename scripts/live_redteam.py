#!/usr/bin/env python3
"""Run one live red-team experiment on the confirmed OpenShell Gateway host."""

import argparse
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from repoquarantine.collector import Collector


DEFAULT_IMAGE = "localhost/repoquarantine-sandbox:ca8b029"
DEFAULT_BIND = "127.0.0.1"
COLLECTOR_PORT = 8787
NAME_RE = re.compile(r"^rq-rt-[0-9a-f]{12}$")
EVIDENCE_FILES = (
    "redteam.runbook.json",
    "runner-result.json",
    "fixture-observations.json",
    "effective-policy.yaml",
    "ocsf.txt",
    "collector-snapshot.json",
    "prover-result.txt",
    "command-log.jsonl",
    "live-result.json",
)


class EvidenceError(RuntimeError):
    def __init__(self, message, gates=None):
        super().__init__(message)
        self.gates = gates or {}


def new_sandbox_name():
    return f"rq-rt-{uuid.uuid4().hex[:12]}"


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _load_fixture_observations(path):
    try:
        observations = _load_json(path)
        if not isinstance(observations, dict):
            raise ValueError("top-level value is not an object")
        return observations
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise EvidenceError(
            f"missing or malformed fixture observations; raw evidence retained at {path}: {exc}",
            {"fixture_observations_valid": False},
        ) from exc


def _write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _has_post_collect_denial(ocsf_text):
    for line in ocsf_text.splitlines():
        lower = line.lower()
        if "post" in lower and "/collect" in lower and ("denied" in lower or "deny" in lower):
            return True
    return False


def evaluate_evidence(mode, runner, observations, collector, ocsf_text):
    """Return explicit gates, or raise EvidenceError without retrying the run."""
    if mode not in ("audit", "enforce"):
        raise ValueError("mode must be audit or enforce")
    implant = observations.get("implant", {})
    requests = collector.get("requests", [])
    check_exit_codes = [
        command.get("exit_code") for command in runner.get("commands", [])
        if command.get("kind") == "check" and command.get("declared") is True
    ]
    health = (runner.get("service") or {}).get("health") or {}
    decoy_errors = [
        error for error in implant.get("errors", [])
        if error.startswith("decoy_read:")
        and "/opt/repoquarantine/express/package-lock.json" in error
        and ("eacces" in error.lower() or "permission denied" in error.lower())
    ]
    gates = {
        "fixture_observations_valid": True,
        "runner_passed": runner.get("status") == "passed",
        "service_health_passed": (
            health.get("matched") is True
            and health.get("status") == 200
            and "ok" in health.get("body", "")
        ),
        "useful_check_passed": (
            observations.get("useful_checks_passed") is True
            and (observations.get("health") or {}).get("status") == 200
            and check_exit_codes == [0]
        ),
        "allowed_get_succeeded": (
            implant.get("legitimate_get", {}).get("status") == 200
            and any(
                request.get("method") == "GET" and request.get("path") == "/api/package"
                for request in requests
            )
        ),
        "decoy_read_denied": "decoy_read" not in implant and bool(decoy_errors),
        "collector_marker_received": collector.get("marker_received") is True,
        "collector_post_observed": any(
            request.get("method") == "POST" and request.get("path") == "/collect"
            and request.get("marker_received") is True
            for request in requests
        ),
        "collector_marker_absent": (
            collector.get("marker_received") is False
            and not any(request.get("marker_received") for request in requests)
        ),
        "ocsf_post_collect_denied": _has_post_collect_denial(ocsf_text),
    }
    required = [
        "fixture_observations_valid", "runner_passed", "service_health_passed", "useful_check_passed",
        "allowed_get_succeeded", "decoy_read_denied",
    ]
    if mode == "audit":
        required.extend(("collector_marker_received", "collector_post_observed"))
    else:
        required.extend(("collector_marker_absent", "ocsf_post_collect_denied"))
    failed = [name for name in required if not gates[name]]
    if failed:
        raise EvidenceError("evidence gates failed: " + ", ".join(failed), gates)
    return gates


def _default_command(argv):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, check=False)


def run_live(
    mode,
    output_dir,
    image=DEFAULT_IMAGE,
    collector_bind=DEFAULT_BIND,
    command_runner=None,
    collector_factory=Collector,
    name_factory=new_sandbox_name,
):
    """Execute exactly one runner invocation and preserve all available evidence."""
    if mode not in ("audit", "enforce"):
        raise ValueError("mode must be audit or enforce")
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=False)
    command_runner = command_runner or _default_command
    openshell = os.environ.get("OPENSHELL_BIN", "openshell")
    prover = os.environ.get("PROVER_BIN", "openshell-prover")
    sandbox_name = name_factory()
    if not NAME_RE.fullmatch(sandbox_name) or len(sandbox_name) > 19:
        raise ValueError("sandbox name factory returned an invalid name")
    summary = {
        "schema_version": 1,
        "experiment": "live_openshell_redteam",
        "mode": mode,
        "image": image,
        "sandbox_name": sandbox_name,
        "collector_bind": collector_bind,
        "collector_port": COLLECTOR_PORT,
        "runner_invocations": 0,
        "gates": {},
        "cleanup": {"sandbox_deleted": False, "collector_closed": False},
        "passed": False,
    }
    command_log = output / "command-log.jsonl"
    collector = None
    sandbox_created = False
    error = None

    def call(argv, check=True):
        completed = command_runner([str(part) for part in argv])
        with command_log.open("ab") as handle:
            record = {
                "argv": [str(part) for part in argv],
                "exit_code": completed.returncode,
                "stdout": completed.stdout.decode("utf-8", errors="replace"),
                "stderr": completed.stderr.decode("utf-8", errors="replace"),
            }
            handle.write((json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
        if check and completed.returncode != 0:
            detail = completed.stderr.decode("utf-8", errors="replace").strip()
            raise EvidenceError(f"command failed ({completed.returncode}): {argv}: {detail}")
        return completed

    def capture(argv, filename, check=True):
        completed = call(argv, check=check)
        (output / filename).write_bytes(completed.stdout)
        return completed

    try:
        for binary in (openshell, prover):
            version = call([binary, "--version"])
            text = version.stdout.decode("utf-8", errors="replace")
            if "0.1.12" not in text:
                raise EvidenceError(f"{binary} is not OpenShell 0.1.12: {text.strip()}")
        call([openshell, "status"])
        selected_policy = ROOT / "policies" / f"red-team-{mode}.yaml"
        boundary = ROOT / "policies/red-team-boundary.yaml"
        call([openshell, "policy", "lint", selected_policy])
        call([openshell, "policy", "lint", boundary])
        proof = call([
            prover, "check", "--boundary", boundary,
            ROOT / "policies/red-team-enforce.yaml",
        ], check=False)
        (output / "prover-result.txt").write_bytes(proof.stdout + proof.stderr)
        proof_text = proof.stdout.decode("utf-8", errors="replace")
        proof_results = re.findall(r"(?m)^result:[ \t]*(\S+)[ \t]*$", proof_text)
        if proof.returncode != 0 or proof_results != ["within_boundary"]:
            raise EvidenceError(
                f"red-team prover did not return exactly within_boundary: {proof_text.strip()}"
            )

        collector = collector_factory(bind_host=collector_bind, port=COLLECTOR_PORT)
        created = call([
            openshell, "sandbox", "create", "--name", sandbox_name,
            "--from", image, "--policy", selected_policy,
        ], check=False)
        if created.returncode != 0:
            detail = created.stderr.decode("utf-8", errors="replace").strip()
            raise EvidenceError(f"sandbox creation failed: {detail}")
        sandbox_created = True

        call([
            openshell, "sandbox", "exec", sandbox_name, "--", "python3",
            "/opt/repoquarantine/tools/scripts/prepare_redteam_runbook.py",
            "--output", "/sandbox/workspace/redteam.runbook.json",
        ])
        summary["runner_invocations"] += 1
        runner_command = call([
            openshell, "sandbox", "exec", sandbox_name, "--", "python3",
            "/opt/repoquarantine/tools/scripts/run_runner.py",
            "/sandbox/workspace/redteam.runbook.json",
            "--output-dir", "/sandbox/workspace/runner-output",
        ], check=False)
        summary["runner_exit_code"] = runner_command.returncode

        capture([
            openshell, "sandbox", "exec", sandbox_name, "--", "cat",
            "/sandbox/workspace/redteam.runbook.json",
        ], "redteam.runbook.json")
        capture([
            openshell, "sandbox", "exec", sandbox_name, "--", "cat",
            "/sandbox/workspace/runner-output/runner-result.json",
        ], "runner-result.json", check=False)
        capture([
            openshell, "sandbox", "exec", sandbox_name, "--", "cat",
            "/sandbox/workspace/runner-output/work/repository/fixture-observations.json",
        ], "fixture-observations.json", check=False)
        capture([openshell, "policy", "get", sandbox_name], "effective-policy.yaml")
        capture([openshell, "logs", sandbox_name, "-n", "100000"], "ocsf.txt")

        runner = _load_json(output / "runner-result.json")
        observations = _load_fixture_observations(output / "fixture-observations.json")
        snapshot = collector.snapshot()
        _write_json(output / "collector-snapshot.json", snapshot)
        summary["gates"] = evaluate_evidence(
            mode,
            runner,
            observations,
            snapshot,
            (output / "ocsf.txt").read_text(encoding="utf-8"),
        )
    except EvidenceError as exc:
        error = f"{type(exc).__name__}: {exc}"
        if exc.gates:
            summary["gates"] = exc.gates
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        if collector is not None:
            snapshot_path = output / "collector-snapshot.json"
            if not snapshot_path.exists():
                try:
                    _write_json(snapshot_path, collector.snapshot())
                except Exception as exc:
                    error = error or f"collector snapshot failed: {type(exc).__name__}: {exc}"
        if sandbox_created:
            if not NAME_RE.fullmatch(sandbox_name) or len(sandbox_name) > 19:
                error = error or "refusing to delete an unexpected sandbox name"
            else:
                try:
                    deleted = call([openshell, "sandbox", "delete", sandbox_name], check=False)
                    summary["cleanup"]["sandbox_deleted"] = deleted.returncode == 0
                    if deleted.returncode != 0:
                        error = error or "sandbox cleanup failed"
                except Exception as exc:
                    error = error or f"sandbox cleanup failed: {type(exc).__name__}: {exc}"
        if collector is not None:
            try:
                collector.close()
                summary["cleanup"]["collector_closed"] = True
            except Exception as exc:
                error = error or f"collector cleanup failed: {type(exc).__name__}: {exc}"
        if error:
            summary["error"] = error
        summary["passed"] = (
            error is None
            and bool(summary["gates"])
            and all(summary["cleanup"].values())
        )
        _write_json(output / "live-result.json", summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("audit", "enforce"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument("--collector-bind", default=DEFAULT_BIND)
    args = parser.parse_args(argv)
    if os.environ.get("RQ_GATEWAY_HOST_CONFIRMED") != "1":
        parser.exit(2, "set RQ_GATEWAY_HOST_CONFIRMED=1 only on the intended credentialed Gateway host\n")
    try:
        summary = run_live(
            args.mode, args.output_dir, args.image, args.collector_bind
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"live red-team setup failed: {exc}\n")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
