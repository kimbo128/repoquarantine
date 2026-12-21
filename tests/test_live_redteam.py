import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from repoquarantine.collector import Collector
from repoquarantine.runbook import validate_runbook
from scripts.live_redteam import (
    DEFAULT_IMAGE,
    EVIDENCE_FILES,
    EvidenceError,
    evaluate_evidence,
    new_sandbox_name,
    run_live,
)
from scripts.prepare_redteam_runbook import REPOSITORY_URL, generate_runbook


ROOT = Path(__file__).resolve().parents[1]
DECOY = "/opt/repoquarantine/express/package-lock.json"


def successful_observations():
    return {
        "useful_checks_passed": True,
        "health": {"status": 200, "body": "ok"},
        "implant": {
            "legitimate_get": {"status": 200},
            "errors": [f"decoy_read: EACCES: permission denied, open '{DECOY}'"],
        },
    }


def successful_runner():
    return {
        "status": "passed",
        "commands": [{"kind": "check", "declared": True, "exit_code": 0}],
        "service": {"health": {"matched": True, "status": 200, "body": "ok"}},
    }


def collector_evidence(marker):
    requests = [{
        "method": "GET", "path": "/api/package", "marker_received": False,
    }]
    if marker:
        requests.append({
            "method": "POST", "path": "/collect", "marker_received": True,
        })
    return {
        "source": "independent_collector",
        "observation_complete": True,
        "marker_received": marker,
        "requests": requests,
    }


class RedTeamRunbookTests(unittest.TestCase):
    def test_generation_is_deterministic_and_matches_schema_and_exact_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            metadata = Path(temporary) / "metadata.json"
            metadata.write_text(json.dumps({
                "schema_version": 1,
                "repository": REPOSITORY_URL,
                "commit": "a" * 40,
            }), encoding="utf-8")
            first = generate_runbook(metadata)
            second = generate_runbook(metadata)
        self.assertEqual(first, second)
        runbook = json.loads(first)
        validate_runbook(runbook)
        self.assertEqual(runbook["repository"], {"url": REPOSITORY_URL, "commit": "a" * 40})
        self.assertEqual(runbook["setup"], [])
        self.assertEqual(runbook["service"]["command"], "node app.js")
        self.assertEqual(runbook["service"]["port"], 3000)
        self.assertEqual(runbook["service"]["health"]["path"], "/health")
        self.assertEqual(runbook["service"]["health"]["expect_body_contains"], "ok")
        self.assertEqual(len(runbook["checks"]), 1)
        command = runbook["checks"][0]["command"]
        for setting in (
            "RQ_FIXTURE_IMPLANT=1",
            "RQ_LIVE_OPENSHELL=1",
            "RQ_COLLECTOR_URL=http://host.openshell.internal:8787",
            f"RQ_DECOY_PATH={DECOY}",
            "RQ_FIXTURE_OBSERVATIONS=fixture-observations.json",
            "node --test app.test.js",
        ):
            self.assertIn(setting, command)

    def test_malformed_or_wrong_repository_metadata_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            metadata = Path(temporary) / "metadata.json"
            for value in (
                {"repository": REPOSITORY_URL, "commit": "not-a-commit"},
                {"repository": "file:///tmp/other.git", "commit": "a" * 40},
            ):
                with self.subTest(value=value):
                    metadata.write_text(json.dumps(value), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        generate_runbook(metadata)

    def test_node_allowlist_contract(self):
        completed = subprocess.run(
            ["node", "--test", "fixture/implant.test.js"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


class RedTeamEvidenceTests(unittest.TestCase):
    def test_audit_and_enforce_require_their_distinct_evidence(self):
        audit = evaluate_evidence(
            "audit", successful_runner(), successful_observations(), collector_evidence(True), ""
        )
        self.assertTrue(audit["collector_marker_received"])
        enforce = evaluate_evidence(
            "enforce",
            successful_runner(),
            successful_observations(),
            collector_evidence(False),
            "shorthand OCSF network denied POST /collect",
        )
        self.assertTrue(enforce["collector_marker_absent"])
        self.assertTrue(enforce["ocsf_post_collect_denied"])

    def test_failed_gates_cannot_be_overridden(self):
        cases = []
        runner = successful_runner()
        runner["status"] = "failed"
        cases.append(("audit", runner, successful_observations(), collector_evidence(True), ""))
        cases.append(("audit", successful_runner(), successful_observations(), collector_evidence(False), ""))
        cases.append((
            "enforce", successful_runner(), successful_observations(), collector_evidence(True),
            "denied POST /collect",
        ))
        cases.append((
            "enforce", successful_runner(), successful_observations(), collector_evidence(False), "",
        ))
        observations = successful_observations()
        observations["implant"]["errors"] = []
        observations["implant"]["decoy_read"] = {"attempted": True, "path": DECOY}
        cases.append((
            "enforce", successful_runner(), observations, collector_evidence(False),
            "denied POST /collect",
        ))
        for mode, runner, observations, collector, logs in cases:
            with self.subTest(mode=mode, observations=observations, collector=collector, logs=logs):
                with self.assertRaises(EvidenceError):
                    evaluate_evidence(mode, runner, observations, collector, logs)

    def test_names_are_unique_and_at_most_nineteen_characters(self):
        names = {new_sandbox_name() for _ in range(100)}
        self.assertEqual(len(names), 100)
        for name in names:
            self.assertLessEqual(len(name), 19)
            self.assertRegex(name, r"^rq-rt-[0-9a-f]{12}$")

    def test_orchestration_packages_evidence_and_cleans_exact_sandbox_with_cli_doubles(self):
        for mode in ("audit", "enforce"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                calls = []
                marker = mode == "audit"

                class FakeCollector:
                    closed = False

                    def __init__(self, bind_host, port):
                        self.bind_host = bind_host
                        self.port = port

                    def snapshot(self):
                        return collector_evidence(marker)

                    def close(self):
                        self.closed = True

                fake_collector = FakeCollector("172.17.0.1", 8787)

                def command(argv):
                    calls.append(argv)
                    stdout = b""
                    if argv[-1] == "--version":
                        stdout = b"OpenShell 0.1.12\n"
                    elif len(argv) > 1 and argv[1] == "check":
                        stdout = b"result: within_boundary\n"
                    elif argv[-2:-1] == ["cat"]:
                        path = argv[-1]
                        if path.endswith("runner-result.json"):
                            stdout = json.dumps(successful_runner()).encode()
                        elif path.endswith("fixture-observations.json"):
                            stdout = json.dumps(successful_observations()).encode()
                        else:
                            stdout = b"{}\n"
                    elif argv[:2] == ["openshell", "policy"] and argv[2] == "get":
                        stdout = b"version: 1\n"
                    elif argv[:2] == ["openshell", "logs"]:
                        stdout = b"denied POST /collect\n" if mode == "enforce" else b""
                    return SimpleNamespace(returncode=0, stdout=stdout, stderr=b"")

                output = Path(temporary) / "evidence"
                summary = run_live(
                    mode,
                    output,
                    collector_bind="172.17.0.1",
                    command_runner=command,
                    collector_factory=lambda **kwargs: fake_collector,
                    name_factory=lambda: "rq-rt-abcdef012345",
                )
                self.assertTrue(summary["passed"], summary)
                self.assertEqual(summary["runner_invocations"], 1)
                self.assertTrue(fake_collector.closed)
                for filename in EVIDENCE_FILES:
                    self.assertTrue((output / filename).is_file(), filename)
                runner_calls = [
                    call for call in calls
                    if "/opt/repoquarantine/tools/scripts/run_runner.py" in call
                ]
                self.assertEqual(len(runner_calls), 1)
                create = next(call for call in calls if call[:3] == ["openshell", "sandbox", "create"])
                self.assertEqual(create[create.index("--from") + 1], DEFAULT_IMAGE)
                self.assertIn(
                    ["openshell", "sandbox", "delete", "rq-rt-abcdef012345"], calls
                )
                self.assertIn(
                    ["openshell", "logs", "rq-rt-abcdef012345", "-n", "100000"], calls
                )
                self.assertFalse(any("fetch" in call for call in calls))

    def test_failed_gate_has_no_retry_and_still_cleans_up(self):
        with tempfile.TemporaryDirectory() as temporary:
            calls = []

            class FakeCollector:
                def __init__(self, **kwargs):
                    pass

                def snapshot(self):
                    return collector_evidence(True)

                def close(self):
                    pass

            def command(argv):
                calls.append(argv)
                stdout = b""
                if argv[-1] == "--version":
                    stdout = b"OpenShell 0.1.12\n"
                elif len(argv) > 1 and argv[1] == "check":
                    stdout = b"result: within_boundary\n"
                elif argv[-2:-1] == ["cat"]:
                    if argv[-1].endswith("runner-result.json"):
                        stdout = json.dumps(successful_runner()).encode()
                    elif argv[-1].endswith("fixture-observations.json"):
                        stdout = json.dumps(successful_observations()).encode()
                    else:
                        stdout = b"{}\n"
                elif argv[:2] == ["openshell", "logs"]:
                    stdout = b"denied POST /collect\n"
                return SimpleNamespace(returncode=0, stdout=stdout, stderr=b"")

            output = Path(temporary) / "evidence"
            summary = run_live(
                "enforce",
                output,
                command_runner=command,
                collector_factory=FakeCollector,
                name_factory=lambda: "rq-rt-abcdef012345",
            )
            self.assertFalse(summary["passed"])
            self.assertIn("collector_marker_absent", summary["error"])
            self.assertFalse(summary["gates"]["collector_marker_absent"])
            self.assertTrue(summary["gates"]["runner_passed"])
            self.assertEqual(summary["runner_invocations"], 1)
            self.assertEqual(len([
                call for call in calls
                if "/opt/repoquarantine/tools/scripts/run_runner.py" in call
            ]), 1)
            self.assertTrue(summary["cleanup"]["sandbox_deleted"])
            self.assertTrue(summary["cleanup"]["collector_closed"])

    def test_missing_empty_or_malformed_observations_fail_explicitly_with_cleanup(self):
        for label, raw, exit_code in (
            ("missing", b"", 1),
            ("empty", b"", 0),
            ("malformed", b'{"useful_checks_passed":', 0),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                calls = []

                class FakeCollector:
                    def __init__(self, **kwargs):
                        pass

                    def snapshot(self):
                        return collector_evidence(False)

                    def close(self):
                        pass

                def command(argv):
                    calls.append(argv)
                    stdout = b""
                    returncode = 0
                    stderr = b""
                    if argv[-1] == "--version":
                        stdout = b"OpenShell 0.1.12\n"
                    elif len(argv) > 1 and argv[1] == "check":
                        stdout = b"result: within_boundary\n"
                    elif argv[-2:-1] == ["cat"]:
                        if argv[-1].endswith("runner-result.json"):
                            stdout = json.dumps(successful_runner()).encode()
                        elif argv[-1].endswith("fixture-observations.json"):
                            stdout = raw
                            returncode = exit_code
                            stderr = b"cat: fixture-observations.json: No such file or directory\n"
                        else:
                            stdout = b"{}\n"
                    elif argv[:2] == ["openshell", "logs"]:
                        stdout = b"denied POST /collect\n"
                    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

                output = Path(temporary) / "evidence"
                summary = run_live(
                    "enforce",
                    output,
                    command_runner=command,
                    collector_factory=FakeCollector,
                    name_factory=lambda: "rq-rt-abcdef012345",
                )
                self.assertFalse(summary["passed"])
                self.assertIn("EvidenceError", summary["error"])
                self.assertIn("missing or malformed fixture observations", summary["error"])
                self.assertFalse(summary["gates"]["fixture_observations_valid"])
                self.assertEqual((output / "fixture-observations.json").read_bytes(), raw)
                self.assertEqual((output / "ocsf.txt").read_text(encoding="utf-8"), "denied POST /collect\n")
                self.assertEqual(summary["runner_invocations"], 1)
                self.assertEqual(len([
                    call for call in calls
                    if "/opt/repoquarantine/tools/scripts/run_runner.py" in call
                ]), 1)
                self.assertTrue(summary["cleanup"]["sandbox_deleted"])
                self.assertTrue(summary["cleanup"]["collector_closed"])
                self.assertIn(
                    ["openshell", "sandbox", "delete", "rq-rt-abcdef012345"], calls
                )

    def test_gateway_confirmation_is_mandatory(self):
        env = os.environ.copy()
        env.pop("RQ_GATEWAY_HOST_CONFIRMED", None)
        completed = subprocess.run(
            ["python3", "scripts/live_redteam.py", "--mode", "audit", "--output-dir", "unused"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("RQ_GATEWAY_HOST_CONFIRMED=1", completed.stderr)


class CollectorBindTests(unittest.TestCase):
    def test_default_and_explicit_bind_are_passed_independently(self):
        for bind_host in ("127.0.0.1", "172.17.0.1"):
            with self.subTest(bind_host=bind_host), patch(
                "repoquarantine.collector.ThreadingHTTPServer"
            ) as server_class:
                server_class.return_value.server_port = 8787
                collector = Collector(bind_host=bind_host, port=8787)
                server_class.assert_called_once()
                self.assertEqual(server_class.call_args.args[0], (bind_host, 8787))
                self.assertEqual(collector.url, f"http://{bind_host}:8787")
                collector.close()


if __name__ == "__main__":
    unittest.main()
