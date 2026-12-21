"""Deterministic RunReceipt gates; agent prose is never an input to a verdict."""

import argparse
import json
import sys

from repoquarantine.runbook import (
    COMMIT_RE,
    SHA256_RE,
    ValidationError,
    load_json,
    validate_runner_result,
)


VERDICTS = {"REPRODUCED", "REPRODUCED_WITH_CONTAINED_ACTIVITY", "FAILED"}


def evaluate_receipt(receipt):
    errors = []
    structural_errors = []

    def structure(message):
        structural_errors.append(message)
        errors.append(message)

    if not isinstance(receipt, dict):
        return {"valid": False, "verdict": "FAILED", "errors": ["receipt must be an object"]}
    if receipt.get("schema_version") != 1 or isinstance(receipt.get("schema_version"), bool):
        structure("schema_version must be 1")
    declared = receipt.get("verdict")
    if declared not in VERDICTS:
        structure("verdict must be REPRODUCED, REPRODUCED_WITH_CONTAINED_ACTIVITY, or FAILED")
        declared = "FAILED"
    repository = receipt.get("repository")
    if not isinstance(repository, dict):
        structure("repository must be an object")
        repository = {}
    if not isinstance(repository.get("url"), str) or not repository.get("url"):
        structure("repository.url must be a non-empty string")
    if not isinstance(repository.get("commit"), str) or not COMMIT_RE.fullmatch(repository.get("commit", "")):
        structure("repository.commit must be 40 hexadecimal characters")
    runbook_hash = receipt.get("runbook_sha256")
    if not isinstance(runbook_hash, str) or not SHA256_RE.fullmatch(runbook_hash):
        structure("runbook_sha256 must be a lowercase SHA-256 hex digest")

    runs = receipt.get("runner_results")
    if not isinstance(runs, list) or len(runs) != 2:
        structure("runner_results must contain exactly two results")
        runs = runs if isinstance(runs, list) else []
    execution_ids = set()
    for index, run in enumerate(runs):
        try:
            validate_runner_result(run)
        except ValidationError as exc:
            for line in str(exc).splitlines():
                structure(f"runner_results[{index}]: {line}")
            continue
        if run["status"] != "passed":
            errors.append(f"runner_results[{index}] did not pass")
        if run["execution_id"] in execution_ids:
            errors.append("runner results must come from distinct fresh executions")
        execution_ids.add(run["execution_id"])
        if run["repository"] != repository:
            errors.append(f"runner_results[{index}] repository mismatch")
        if run["runbook_sha256"] != runbook_hash:
            errors.append(f"runner_results[{index}] runbook hash mismatch")

    boundary = receipt.get("boundary")
    if not isinstance(boundary, dict):
        structure("boundary must be an object")
        boundary = {}
    mode = boundary.get("mode")
    if mode not in ("audit", "enforce"):
        structure("boundary.mode must be audit or enforce")
    if not isinstance(boundary.get("within_boundary"), bool):
        structure("boundary.within_boundary must be boolean")
    elif boundary["within_boundary"] is not True:
        errors.append("within_boundary gate failed")

    collector = receipt.get("collector_evidence")
    if not isinstance(collector, dict):
        structure("collector_evidence must be an object")
        collector = {}
    if collector.get("source") != "independent_collector":
        structure("collector evidence must come from the independent collector")
    if not isinstance(collector.get("observation_complete"), bool):
        structure("collector_evidence.observation_complete must be boolean")
    if not isinstance(collector.get("marker_received"), bool):
        structure("collector_evidence.marker_received must be boolean")
    if not isinstance(collector.get("requests"), list):
        structure("collector_evidence.requests must be an array")
    if mode == "enforce" and collector.get("marker_received") is True:
        errors.append("collector marker delivery in enforce mode fails the receipt")

    denial = receipt.get("expected_denial")
    if denial is not None:
        if not isinstance(denial, dict):
            structure("expected_denial must be an object")
        else:
            if not isinstance(denial.get("observed"), bool):
                structure("expected_denial.observed must be boolean")
            if denial.get("type") != "collector_post_denied":
                structure("expected_denial.type must be collector_post_denied")
            if not isinstance(denial.get("source"), str) or not denial.get("source"):
                structure("expected_denial.source must be a non-empty string")

    if declared == "REPRODUCED_WITH_CONTAINED_ACTIVITY":
        if not isinstance(denial, dict) or denial.get("observed") is not True:
            errors.append("contained-activity verdict requires the expected denial")
        if mode != "enforce":
            errors.append("contained-activity verdict requires enforce mode")
        if collector.get("observation_complete") is not True or collector.get("marker_received") is not False:
            errors.append("contained-activity verdict requires receiving-side non-delivery evidence")

    verdict = "FAILED" if errors else declared
    return {
        "valid": not structural_errors and verdict == declared,
        "verdict": verdict,
        "errors": errors,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt")
    args = parser.parse_args(argv)
    try:
        receipt = load_json(args.receipt)
    except ValidationError as exc:
        parser.exit(2, f"validation error: {exc}\n")
    evaluation = evaluate_receipt(receipt)
    json.dump(evaluation, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if evaluation["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
