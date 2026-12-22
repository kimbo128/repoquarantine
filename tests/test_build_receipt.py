import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from repoquarantine.receipt import evaluate_receipt
from scripts.build_receipt import ReceiptBuildError, build_receipt, render
from scripts.prepare_repo import generate_runbook


ROOT = Path(__file__).resolve().parents[1]
URL = "https://github.com/example/project"
COMMIT = "a" * 40
START = 1797897600  # 2026-12-22T00:00:00Z
CLONE = f"HTTP:GET [INFO] ALLOWED GET {URL}.git/info/refs [policy:github engine:l7]"
DNS = "NET:REFUSE [MED] DENIED registry.example [reason:policy_dns_ineligible]"


def log_line(seconds, event):
    return f"[{START + seconds:.3f}] [sandbox] [OCSF ] [ocsf] {event}\n"


class BuildReceiptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "prover-result.txt").write_text("result: within_boundary\n", encoding="utf-8")
        for role in ("scout", "verifier"):
            directory = self.root / role
            directory.mkdir()
            runbook = json.dumps(generate_runbook(URL, COMMIT)).encode()
            (directory / "runbook.json").write_bytes(runbook)
            (directory / "effective-policy.yaml").write_text("        enforcement: enforce\n", encoding="utf-8")
            self.write_runner(role)
            self.write_log(role)

    def write_runner(self, role, **changes):
        digest = hashlib.sha256((self.root / role / "runbook.json").read_bytes()).hexdigest()
        result = {
            "schema_version": 1,
            "execution_id": f"run-{role}",
            "repository": {"url": URL + ".git", "commit": COMMIT},
            "runbook_sha256": digest,
            "status": "passed",
            "workdir_fresh": True,
            "started_at": "2026-12-22T00:00:01Z",
            "ended_at": "2026-12-22T00:00:20Z",
            "duration_seconds": 19.0,
            "commands": [{"kind": "repository", "ended_at": "2026-12-22T00:00:05Z"}],
            "service": None,
            "failure": None,
        }
        result.update(changes)
        (self.root / role / "runner-result.json").write_text(json.dumps(result), encoding="utf-8")

    def write_log(self, role, *events):
        lines = [log_line(2, CLONE), *events, log_line(30, "PROC:LAUNCH [INFO] /usr/bin/bash(1)")]
        (self.root / role / "ocsf.txt").write_text("".join(lines), encoding="utf-8")

    def test_quiet_runs_are_reproduced(self):
        receipt = build_receipt(self.root)
        self.assertEqual(receipt["verdict"], "REPRODUCED")
        self.assertTrue(evaluate_receipt(receipt)["valid"])
        self.assertIn("no attempt outside the policy", render(receipt))

    def test_denied_attempts_are_counted_and_change_the_verdict(self):
        connect = (
            "NET:OPEN [MED] DENIED /usr/local/bin/node(77) -> tracker.example:443 "
            "[policy:- engine:opa] [reason:no matching policy]"
        )
        self.write_log("scout", log_line(7, DNS), log_line(8, DNS), log_line(9, connect))
        receipt = build_receipt(self.root)
        self.assertEqual(receipt["verdict"], "REPRODUCED_WITH_CONTAINED_ACTIVITY")
        attempts = receipt["openshell_evidence"]["denied_attempts"]
        self.assertEqual(
            [(item["run"], item["target"], item["count"]) for item in attempts],
            [("scout", "tracker.example:443", 1), ("scout", "registry.example", 2)],
        )
        self.assertIn("registry.example (scout 2x)", render(receipt))
        self.assertIn("tracker.example (scout 1x)", render(receipt))

    def test_events_outside_the_repository_window_are_not_blamed_on_the_repository(self):
        self.write_log("scout", log_line(3, DNS), log_line(25, DNS))
        self.assertEqual(build_receipt(self.root)["verdict"], "REPRODUCED")

    def test_truncated_logs_never_produce_a_receipt(self):
        log = self.root / "verifier" / "ocsf.txt"
        log.write_text(log_line(30, "PROC:LAUNCH [INFO] /usr/bin/bash(1)"), encoding="utf-8")
        with self.assertRaisesRegex(ReceiptBuildError, "does not contain this run's clone"):
            build_receipt(self.root)
        log.write_text(log_line(2, CLONE), encoding="utf-8")
        with self.assertRaisesRegex(ReceiptBuildError, "ends before the run"):
            build_receipt(self.root)

    def test_failed_run_and_failed_prover_give_a_failed_receipt(self):
        self.write_runner("verifier", status="failed")
        self.assertEqual(build_receipt(self.root)["verdict"], "FAILED")
        self.write_runner("verifier")
        (self.root / "prover-result.txt").write_text("result: outside_boundary\n", encoding="utf-8")
        self.assertEqual(build_receipt(self.root)["verdict"], "FAILED")

    def test_audit_policy_cannot_claim_contained_activity(self):
        self.write_log("scout", log_line(7, DNS))
        (self.root / "scout" / "effective-policy.yaml").write_text(
            "        enforcement: audit\n", encoding="utf-8"
        )
        receipt = build_receipt(self.root)
        self.assertEqual(receipt["boundary"]["mode"], "audit")
        self.assertEqual(receipt["verdict"], "FAILED")

    def test_different_runbook_bytes_are_rejected(self):
        path = self.root / "verifier" / "runbook.json"
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ReceiptBuildError, "identical runbook bytes"):
            build_receipt(self.root)

    def test_receipt_cannot_hide_attempts_or_drop_its_evidence(self):
        self.write_log("scout", log_line(7, DNS))
        receipt = build_receipt(self.root)
        self.assertFalse(evaluate_receipt({**receipt, "verdict": "REPRODUCED"})["valid"])
        without = {key: value for key, value in receipt.items() if key != "openshell_evidence"}
        self.assertFalse(evaluate_receipt(without)["valid"])
        incomplete = json.loads(json.dumps(receipt))
        incomplete["openshell_evidence"]["log_complete"] = False
        self.assertFalse(evaluate_receipt(incomplete)["valid"])

    def test_cli_writes_then_detects_a_manipulated_receipt(self):
        command = [sys.executable, str(ROOT / "scripts" / "build_receipt.py"), str(self.root)]
        first = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(first.returncode, 0, first.stderr)
        check = subprocess.run([*command, "--check"], capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(check.returncode, 0, check.stderr)
        path = self.root / "RunReceipt.json"
        path.write_text(path.read_text(encoding="utf-8").replace("run-scout", "run-other"), encoding="utf-8")
        forged = subprocess.run([*command, "--check"], capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(forged.returncode, 2)
        self.assertIn("does not match the raw evidence", forged.stderr)


if __name__ == "__main__":
    unittest.main()
