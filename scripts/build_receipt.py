#!/usr/bin/env python3
"""Compute a RunReceipt from two recorded runs and their OpenShell logs.

RUN_DIR holds raw evidence only; nothing in it is executed:

    prover-result.txt
    scout/     runbook.json  runner-result.json  effective-policy.yaml  ocsf.txt
    verifier/  runbook.json  runner-result.json  effective-policy.yaml  ocsf.txt
"""

import argparse
import datetime
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repoquarantine.receipt import evaluate_receipt
from repoquarantine.runbook import (
    ValidationError,
    load_json,
    validate_runbook,
    validate_runner_result,
)


ROLES = ("scout", "verifier")
PROVER_RE = re.compile(r"(?m)^result:[ \t]*(\S+)[ \t]*$")
LINE_RE = re.compile(
    r"^\[(?P<time>\d+\.\d+)\] \[sandbox\] \[OCSF ?\] \[ocsf\] "
    r"(?P<event>[A-Z]+:[A-Z]+) \[[A-Z]+\] (?P<decision>ALLOWED|DENIED) (?P<detail>.+)$"
)
REASON_RE = re.compile(r"reason:([A-Za-z0-9_]+)")
ENFORCEMENT_RE = re.compile(r"(?m)^\s*enforcement:[ \t]*(\S+)[ \t]*$")
UNPRINTABLE_RE = re.compile(r"[^\x20-\x7e]")


class ReceiptBuildError(ValueError):
    """Evidence is missing, incomplete or inconsistent."""


def _timestamp(value, label):
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError) as exc:
        raise ReceiptBuildError(f"{label} is not a valid timestamp: {value!r}") from exc


def _read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ReceiptBuildError(f"cannot read {path}: {exc}") from exc


def _target(detail):
    """What the denied event was aimed at, without the log's bracketed metadata."""

    target = detail.split(" [", 1)[0]
    target = target.rsplit(" -> ", 1)[-1]
    return UNPRINTABLE_RE.sub("?", target)[:300]


def denied_attempts(log, runner, role):
    """Return denied events that fall into the time the repository's code ran.

    The window opens when the runner has checked out the commit and closes when
    the run ends, so the runner's own clone and the agent's shell are excluded.
    """

    url = runner["repository"]["url"]
    clone_seen = False
    end = _timestamp(runner["ended_at"], f"{role} ended_at")
    checkouts = [
        _timestamp(command.get("ended_at"), f"{role} checkout ended_at")
        for command in runner["commands"]
        if isinstance(command, dict) and command.get("kind") == "repository"
    ]
    if not checkouts:
        raise ReceiptBuildError(f"{role}: runner result has no repository checkout")
    start = max(checkouts)
    counts = Counter()
    last = 0.0
    for line in log.splitlines():
        stamp = re.match(r"^\[(\d+\.\d+)\]", line)
        if stamp:
            last = max(last, float(stamp.group(1)))
        match = LINE_RE.match(line)
        if not match:
            continue
        detail = match.group("detail")
        if match.group("decision") == "ALLOWED":
            clone_seen = clone_seen or f"GET {url}/info/refs" in detail
            continue
        if start <= float(match.group("time")) <= end:
            reason = REASON_RE.search(detail)
            counts[(match.group("event"), _target(detail), reason.group(1) if reason else "denied")] += 1
    # `openshell logs` returns 200 lines by default. A cut log could hide a denial.
    if not clone_seen:
        raise ReceiptBuildError(
            f"{role}: the OpenShell log does not contain this run's clone of {url}; "
            "export the full log with `openshell logs NAME -n 100000`"
        )
    if last < end:
        raise ReceiptBuildError(f"{role}: the OpenShell log ends before the run does")
    return [
        {"run": role, "event": event, "target": target, "reason": reason, "count": count}
        for (event, target, reason), count in sorted(counts.items())
    ]


def build_receipt(run_dir):
    run_dir = Path(run_dir)
    prover = PROVER_RE.findall(_read(run_dir / "prover-result.txt"))
    runners, attempts, runbooks, modes = [], [], [], set()
    for role in ROLES:
        directory = run_dir / role
        try:
            runner = validate_runner_result(load_json(directory / "runner-result.json"))
            validate_runbook(load_json(directory / "runbook.json"))
            runbooks.append((directory / "runbook.json").read_bytes())
        except (ValidationError, OSError) as exc:
            raise ReceiptBuildError(f"{role}: {exc}") from exc
        enforcement = ENFORCEMENT_RE.findall(_read(directory / "effective-policy.yaml"))
        if not enforcement or set(enforcement) - {"audit", "enforce"}:
            raise ReceiptBuildError(f"{role}: effective-policy.yaml has no usable enforcement mode")
        modes.update(enforcement)
        runners.append(runner)
        attempts.extend(denied_attempts(_read(directory / "ocsf.txt"), runner, role))
    if runbooks[0] != runbooks[1]:
        raise ReceiptBuildError("Scout and Verifier did not use identical runbook bytes")

    receipt = {
        "schema_version": 1,
        "repository": runners[0]["repository"],
        "runbook_sha256": hashlib.sha256(runbooks[0]).hexdigest(),
        "runner_results": runners,
        "boundary": {
            "mode": "enforce" if modes == {"enforce"} else "audit",
            "within_boundary": prover == ["within_boundary"],
        },
        "openshell_evidence": {"source": "openshell_ocsf", "log_complete": True, "denied_attempts": attempts},
        "verdict": "REPRODUCED_WITH_CONTAINED_ACTIVITY" if attempts else "REPRODUCED",
    }
    if not evaluate_receipt(receipt)["valid"]:
        receipt["verdict"] = "FAILED"
    return receipt


def render(receipt):
    """A short human-readable version of the receipt."""

    evaluation = evaluate_receipt(receipt)
    repository = receipt["repository"]
    rows = [("repo", repository["url"].removesuffix(".git")), ("commit", repository["commit"][:12])]
    for role, runner in zip(ROLES, receipt["runner_results"]):
        rows.append((role, f"{runner['status']} in {runner['duration_seconds']:.1f} s"))
    rows.append(("same steps", f"yes, sha256 {receipt['runbook_sha256'][:12]}"))
    rows.append(("policy", "within_boundary" if receipt["boundary"]["within_boundary"] else "OUTSIDE BOUNDARY"))
    attempts = receipt["openshell_evidence"]["denied_attempts"]
    if not attempts:
        rows.append(("blocked", "nothing: no attempt outside the policy"))
    # One lookup and one connection to the same host read as one line here. The
    # JSON receipt keeps every event with its reason.
    hosts = {}
    for item in attempts:
        host = re.sub(r":\d+$", "", item["target"])
        hosts.setdefault(host, Counter())[item["run"]] += item["count"]
    for index, (host, runs) in enumerate(sorted(hosts.items())):
        seen = ", ".join(f"{role} {runs[role]}x" for role in ROLES if runs[role])
        rows.append(("blocked" if index == 0 else "", f"{host} ({seen})"))
    rows.append(("verdict", receipt["verdict"]))
    rows.extend(("problem", error) for error in evaluation["errors"])
    return "\n".join(["RunReceipt"] + [f"  {label:<11}{value}" for label, value in rows])


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("run_dir", type=Path, metavar="RUN_DIR")
    parser.add_argument(
        "--check", action="store_true",
        help="recompute and compare with the existing RUN_DIR/RunReceipt.json instead of writing it",
    )
    args = parser.parse_args(argv)
    path = args.run_dir / "RunReceipt.json"
    try:
        receipt = build_receipt(args.run_dir)
        if args.check:
            if load_json(path) != receipt:
                raise ReceiptBuildError(f"{path} does not match the raw evidence")
        else:
            path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (ReceiptBuildError, ValidationError, OSError) as exc:
        parser.exit(2, f"no receipt: {exc}\n")
    print(render(receipt))
    print(f"  {'file':<11}{path.as_posix()}{' matches the raw evidence' if args.check else ''}")
    return 0 if receipt["verdict"] != "FAILED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
