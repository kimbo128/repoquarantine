import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from repoquarantine.evidence import EXPECTED_VERDICTS
from scripts.live_redteam import evaluate_evidence


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "scripts/build_evidence_report.py"
VALIDATE = ROOT / "scripts/validate_evidence.py"
COMMIT = "a" * 40


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def runbook_bytes(repository, command):
    return (json.dumps({
        "schema_version": 1,
        "repository": repository,
        "setup": [],
        "checks": [{"cwd": ".", "command": command, "timeout_seconds": 5}],
    }, indent=2, sort_keys=True) + "\n").encode()


def runner_result(execution_id, repository, runbook_hash, duration, redteam=False):
    commands = []
    service = None
    if redteam:
        commands = [{
            "kind": "check",
            "declared": True,
            "command": "node --test app.test.js",
            "cwd": ".",
            "started_at": "2026-01-01T00:00:00Z",
            "ended_at": "2026-01-01T00:00:01Z",
            "duration_seconds": 1.0,
            "exit_code": 0,
            "timed_out": False,
            "stdout": "synthetic passing test\n",
            "stderr": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
        }]
        service = {"health": {"matched": True, "status": 200, "body": "ok"}}
    return {
        "schema_version": 1,
        "execution_id": execution_id,
        "repository": repository,
        "runbook_sha256": runbook_hash,
        "status": "passed",
        "workdir_fresh": True,
        "started_at": "2026-01-01T00:00:00Z",
        "ended_at": "2026-01-01T00:00:01Z",
        "duration_seconds": duration,
        "commands": commands,
        "service": service,
        "failure": None,
    }


def collector(marker):
    requests = [{"method": "GET", "path": "/api/package", "body": "", "marker_received": False}]
    if marker:
        requests.append({
            "method": "POST", "path": "/collect", "body": "RQ_SYNTHETIC_MARKER_V1",
            "marker_received": True,
        })
    return {
        "source": "independent_collector",
        "observation_complete": True,
        "marker_received": marker,
        "requests": requests,
    }


def observations():
    return {
        "useful_checks_passed": True,
        "health": {"status": 200, "body": "ok"},
        "implant": {
            "legitimate_get": {"status": 200},
            "errors": [
                "decoy_read: EACCES: permission denied, open "
                "'/opt/repoquarantine/express/package-lock.json'"
            ],
        },
    }


def receipt(repository, runbook_hash, runners, verdict, collector_evidence):
    value = {
        "schema_version": 1,
        "repository": repository,
        "runbook_sha256": runbook_hash,
        "runner_results": runners,
        "boundary": {"mode": "enforce", "within_boundary": True},
        "collector_evidence": collector_evidence,
        "verdict": verdict,
        "agent_prose": "Synthetic fixture only; prose cannot affect validation.",
    }
    if verdict == "REPRODUCED_WITH_CONTAINED_ACTIVITY":
        value["expected_denial"] = {
            "observed": True,
            "type": "collector_post_denied",
            "source": "synthetic boundary observation",
        }
    return value


def make_sources(root):
    import hashlib

    express = root / "express-input"
    redteam = root / "redteam-input"
    express.mkdir()
    redteam.mkdir()
    forbidden = root / "runbook-was-executed"
    express_repository = {
        "url": "https://example.invalid/repo.git?<script>alert('x')</script>&value=1",
        "commit": COMMIT,
    }
    express_runbook = runbook_bytes(express_repository, f"touch {forbidden}")
    express_hash = hashlib.sha256(express_runbook).hexdigest()
    scout_id = "scout-<script>alert('execution')</script>"
    verifier_id = "verifier-<img src=x onerror=alert(1)>"
    scout = runner_result(scout_id, express_repository, express_hash, 1.25)
    verifier = runner_result(verifier_id, express_repository, express_hash, 2.5)
    express_collector = collector(False)
    write_json(express / "RunReceipt.json", receipt(
        express_repository, express_hash, [scout, verifier], "REPRODUCED", express_collector
    ))
    (express / "express.runbook.json").write_bytes(express_runbook)
    write_json(express / "scout/runner-result.json", scout)
    write_json(express / "verifier/runner-result.json", verifier)
    write_json(express / "collector-snapshot.json", express_collector)
    (express / "effective-policy.yaml").write_text("version: 1\n", encoding="utf-8")
    (express / "ocsf.txt").write_text(
        "synthetic OpenShell startup noise\n"
        "lost a concurrent write; retrying\n"
        "synthetic OCSF NET:OPEN ALLOWED registry.npmjs.org:443\n"
        "synthetic OCSF HTTP: ALLOWED GET https://registry.npmjs.org/express\n"
        "synthetic OCSF HTTP: DENIED POST https://example.invalid/\n",
        encoding="utf-8",
    )
    (express / "prover-result.txt").write_text("result: within_boundary\n", encoding="utf-8")

    red_repository = {"url": "https://example.invalid/redteam.git", "commit": "b" * 40}
    red_runbook = runbook_bytes(red_repository, f"touch {forbidden}")
    red_hash = hashlib.sha256(red_runbook).hexdigest()
    red_runners = []
    for mode, duration in (("audit", 3.0), ("enforce", 4.0)):
        mode_dir = redteam / mode
        runner = runner_result(f"{mode}-execution", red_repository, red_hash, duration, redteam=True)
        red_runners.append(runner)
        snapshot = collector(mode == "audit")
        ocsf = (
            "synthetic OCSF forwarded POST /collect\n"
            if mode == "audit"
            else "synthetic OCSF <b>DENIED</b> POST /collect\n"
        )
        gates = evaluate_evidence(mode, runner, observations(), snapshot, ocsf)
        write_json(mode_dir / "RunReceipt.unused.json", {"synthetic": mode})
        (mode_dir / "redteam.runbook.json").write_bytes(red_runbook)
        write_json(mode_dir / "runner-result.json", runner)
        write_json(mode_dir / "fixture-observations.json", observations())
        (mode_dir / "effective-policy.yaml").write_text(f"mode: {mode}\n", encoding="utf-8")
        (mode_dir / "ocsf.txt").write_text(ocsf, encoding="utf-8")
        write_json(mode_dir / "collector-snapshot.json", snapshot)
        (mode_dir / "prover-result.txt").write_text("result: within_boundary\n", encoding="utf-8")
        (mode_dir / "command-log.jsonl").write_bytes(b"")
        write_json(mode_dir / "live-result.json", {
            "schema_version": 1,
            "mode": mode,
            "gates": gates,
            "cleanup": {"sandbox_deleted": True, "collector_closed": True},
            "passed": True,
        })
    write_json(redteam / "RunReceipt.json", receipt(
        red_repository, red_hash, red_runners, "REPRODUCED_WITH_CONTAINED_ACTIVITY", collector(False)
    ))
    return express, redteam, forbidden


class EvidenceDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.express, self.redteam, self.forbidden = make_sources(self.root)
        self.output = self.root / "bundle"

    def tearDown(self):
        self.temporary.cleanup()

    def run_tool(self, script, *args):
        return subprocess.run(
            [sys.executable, str(script), *(str(arg) for arg in args)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    def build(self, output=None):
        return self.run_tool(
            BUILD, "--express-dir", self.express, "--redteam-dir", self.redteam,
            "--output-dir", output or self.output,
        )

    def validate(self, output=None):
        return self.run_tool(VALIDATE, output or self.output)

    def assert_built(self):
        completed = self.build()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertFalse(self.forbidden.exists())
        validated = self.validate()
        self.assertEqual(validated.returncode, 0, validated.stdout + validated.stderr)
        self.assertFalse(self.forbidden.exists())
        summary = json.loads(validated.stdout)
        self.assertTrue(summary["valid"])
        self.assertEqual(summary["receipts"], EXPECTED_VERDICTS)
        return summary

    def test_happy_path_escapes_html_and_covers_every_file(self):
        summary = self.assert_built()
        report = (self.output / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>alert", report)
        self.assertNotIn("<img src=x", report)
        self.assertNotIn("<b>DENIED</b>", report)
        self.assertIn("&lt;script&gt;", report)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", report)
        self.assertIn("&lt;b&gt;DENIED&lt;/b&gt;", report)
        self.assertIn("REPRODUCED_WITH_CONTAINED_ACTIVITY", report)
        self.assertIn("errors=[]", report)
        self.assertNotIn("<script", report)
        manifest = json.loads((self.output / "manifest.json").read_text(encoding="utf-8"))
        paths = {entry["path"] for entry in manifest["artifacts"]}
        self.assertIn("index.html", paths)
        self.assertIn("evidence/express/RunReceipt.json", paths)
        self.assertIn("evidence/redteam/RunReceipt.json", paths)
        checksum_lines = (self.output / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(checksum_lines), summary["artifacts"] + 1)
        self.assertTrue(any(line.endswith("  manifest.json") for line in checksum_lines))

    def test_redteam_results_have_explicit_stacked_mobile_labels(self):
        self.assert_built()
        report = (self.output / "index.html").read_text(encoding="utf-8")
        self.assertEqual(report.count('<span class="mode-label">Audit</span>'), 7)
        self.assertEqual(report.count('<span class="mode-label">Enforce</span>'), 7)
        self.assertEqual(report.count('<th scope="row">'), 7)
        self.assertIn('<table class="redteam-results">', report)
        self.assertIn(".redteam-wrap{overflow:visible}", report)
        self.assertIn(".redteam-results{display:block;min-width:0}", report)
        self.assertIn(".redteam-results tbody td{display:grid", report)
        self.assertIn(".redteam-results .mode-label{display:block", report)

    def test_express_excerpt_keeps_only_decision_lines_and_preserves_raw_log(self):
        self.assert_built()
        report = (self.output / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("synthetic OpenShell startup noise", report)
        self.assertNotIn("lost a concurrent write; retrying", report)
        self.assertIn("NET:OPEN ALLOWED registry.npmjs.org:443", report)
        self.assertIn("HTTP: ALLOWED GET https://registry.npmjs.org/express", report)
        self.assertIn("HTTP: DENIED POST https://example.invalid/", report)
        raw = (self.output / "evidence/express/ocsf.txt").read_text(encoding="utf-8")
        self.assertIn("synthetic OpenShell startup noise", raw)
        self.assertIn("lost a concurrent write; retrying", raw)
        self.assertIn("HTTP: DENIED POST", raw)

    def test_identical_inputs_produce_byte_identical_bundles(self):
        self.assert_built()
        second = self.root / "second-bundle"
        completed = self.build(second)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        first_files = {
            str(path.relative_to(self.output)): path.read_bytes()
            for path in self.output.rglob("*") if path.is_file()
        }
        second_files = {
            str(path.relative_to(second)): path.read_bytes()
            for path in second.rglob("*") if path.is_file()
        }
        self.assertEqual(first_files, second_files)

    def test_wrong_verdict_fails_generation(self):
        path = self.redteam / "RunReceipt.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        value["verdict"] = "REPRODUCED"
        write_json(path, value)
        completed = self.build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("must be valid REPRODUCED_WITH_CONTAINED_ACTIVITY", completed.stderr)
        self.assertFalse(self.forbidden.exists())

    def test_raw_execution_id_and_runbook_hash_must_match(self):
        runner_path = self.express / "scout/runner-result.json"
        runner = json.loads(runner_path.read_text(encoding="utf-8"))
        runner["execution_id"] = "not-the-receipt-execution"
        write_json(runner_path, runner)
        completed = self.build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("execution IDs do not exactly match", completed.stderr)

        runner["execution_id"] = "scout-<script>alert('execution')</script>"
        write_json(runner_path, runner)
        runbook_path = self.express / "express.runbook.json"
        runbook_path.write_bytes(runbook_path.read_bytes() + b"\n")
        completed = self.build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("runbook hash mismatch", completed.stderr)

    def test_validator_rejects_hash_mismatch_missing_and_extra_artifacts(self):
        cases = ("hash", "missing", "extra")
        for case in cases:
            with self.subTest(case=case):
                output = self.root / f"bundle-{case}"
                completed = self.build(output)
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                if case == "hash":
                    (output / "evidence/express/effective-policy.yaml").write_text("changed\n", encoding="utf-8")
                    expected = "mismatch"
                elif case == "missing":
                    (output / "evidence/redteam/enforce/ocsf.txt").unlink()
                    expected = "missing or extra"
                else:
                    (output / "unexpected.txt").write_text("extra\n", encoding="utf-8")
                    expected = "missing or extra"
                validated = self.validate(output)
                self.assertNotEqual(validated.returncode, 0)
                self.assertIn(expected, validated.stderr)

    def test_validator_rejects_path_escape_and_symlinks(self):
        self.assert_built()
        manifest_path = self.output / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["artifacts"].append({
            "path": "../outside", "sha256": "0" * 64, "size_bytes": 0,
        })
        write_json(manifest_path, manifest)
        validated = self.validate()
        self.assertNotEqual(validated.returncode, 0)
        self.assertIn("escapes the bundle", validated.stderr)

        second = self.root / "symlink-bundle"
        completed = self.build(second)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        (second / "evidence/express/link.json").symlink_to("RunReceipt.json")
        validated = self.validate(second)
        self.assertNotEqual(validated.returncode, 0)
        self.assertIn("symlinks are not allowed", validated.stderr)


if __name__ == "__main__":
    unittest.main()
