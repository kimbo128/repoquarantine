import json
import socket
import tempfile
import unittest
from pathlib import Path

from common import make_git_repo, service_definition, unused_port, write_runbook
from repoquarantine.runbook import validate_runner_result
from repoquarantine.runner import run_runbook


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.repo, self.commit = make_git_repo(self.root)
        self.output_counter = 0

    def tearDown(self):
        self.temporary.cleanup()

    def output(self):
        self.output_counter += 1
        return self.root / f"output-{self.output_counter}"

    def test_success_captures_actual_commands_and_result_schema(self):
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            setup=[{"cwd": ".", "command": "printf setup-ok", "timeout_seconds": 5}],
            checks=[{"cwd": "subdirectory", "command": "pwd", "timeout_seconds": 5}],
        )
        output_dir = self.output()
        result = run_runbook(runbook, output_dir)
        self.assertEqual(result["status"], "passed")
        self.assertIsNone(result["failure"])
        validate_runner_result(result)
        setup = next(item for item in result["commands"] if item["kind"] == "setup")
        check = next(item for item in result["commands"] if item["kind"] == "check")
        self.assertEqual(setup["stdout"], "setup-ok")
        self.assertEqual(setup["exit_code"], 0)
        self.assertEqual(check["cwd"], "subdirectory")
        self.assertTrue(check["stdout"].endswith("/subdirectory\n"))
        result_file = output_dir / "runner-result.json"
        self.assertEqual(json.loads(result_file.read_text(encoding="utf-8"))["status"], "passed")

    def test_commit_mismatch_fails(self):
        runbook = write_runbook(self.root, self.repo, "0" * 40)
        result = run_runbook(runbook, self.output())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["stage"], "repository")

    def test_declared_command_failure_fails(self):
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            checks=[{"cwd": ".", "command": "printf failure >&2; exit 7", "timeout_seconds": 5}],
        )
        result = run_runbook(runbook, self.output())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["stage"], "check")
        check = next(item for item in result["commands"] if item["kind"] == "check")
        self.assertEqual(check["exit_code"], 7)
        self.assertEqual(check["stderr"], "failure")

    def test_timeout_fails_and_is_recorded(self):
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            checks=[{"cwd": ".", "command": "sleep 5", "timeout_seconds": 1}],
        )
        result = run_runbook(runbook, self.output())
        self.assertEqual(result["status"], "failed")
        check = next(item for item in result["commands"] if item["kind"] == "check")
        self.assertTrue(check["timed_out"])

    def test_health_mismatch_fails(self):
        port = unused_port()
        service = service_definition(port, body="wrong-body")
        runbook = write_runbook(self.root, self.repo, self.commit, service=service)
        result = run_runbook(runbook, self.output(), health_timeout=0.3)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["stage"], "health")
        self.assertFalse(result["service"]["health"]["matched"])

    def test_service_is_cleaned_up_after_check_failure(self):
        port = unused_port()
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            checks=[{"cwd": ".", "command": "exit 9", "timeout_seconds": 5}],
            service=service_definition(port),
        )
        result = run_runbook(runbook, self.output(), health_timeout=2)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["service"]["cleanup"]["attempted"])
        self.assertIsNotNone(result["service"]["cleanup"]["exit_code"])
        with socket.socket() as sock:
            sock.settimeout(0.2)
            self.assertNotEqual(sock.connect_ex(("127.0.0.1", port)), 0)

    def test_logs_are_bounded_and_marked_truncated(self):
        command = "python3 -c \"import sys;sys.stdout.write('A'*5000);sys.stderr.write('B'*5000)\""
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            checks=[{"cwd": ".", "command": command, "timeout_seconds": 5}],
        )
        result = run_runbook(runbook, self.output(), log_limit=1024)
        check = next(item for item in result["commands"] if item["kind"] == "check")
        self.assertEqual(len(check["stdout"].encode()), 1024)
        self.assertEqual(len(check["stderr"].encode()), 1024)
        self.assertTrue(check["stdout_truncated"])
        self.assertTrue(check["stderr_truncated"])

    def test_npm_metadata_is_labelled_and_non_fatal(self):
        runbook_path = write_runbook(self.root, self.repo, self.commit)
        runbook = json.loads(runbook_path.read_text(encoding="utf-8"))
        runbook["capture_npm_dependency_metadata"] = True
        runbook_path.write_text(json.dumps(runbook), encoding="utf-8")
        result = run_runbook(runbook_path, self.output())
        self.assertEqual(result["status"], "passed")
        metadata = next(item for item in result["commands"] if item["kind"] == "dependency_metadata")
        self.assertFalse(metadata["declared"])
        self.assertEqual(metadata["label"], "npm dependency metadata (non-fatal)")


if __name__ == "__main__":
    unittest.main()
