import json
import os
import shlex
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from common import make_git_repo, service_definition, unused_port, write_runbook
from repoquarantine.runbook import validate_runner_result
from repoquarantine.runner import _environment, run_runbook


CA_ENV_NAMES = (
    "SSL_CERT_FILE",
    "CURL_CA_BUNDLE",
    "GIT_SSL_CAINFO",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "DENO_CERT",
)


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

    def test_target_receives_openshell_ca_files_but_not_parent_secrets(self):
        ca_root = self.root / "ca"
        material = ca_root / "material"
        material.mkdir(parents=True)
        bundle = material / "ca-bundle.crt"
        certificate = material / "ca.crt"
        bundle.write_text("bundle\n", encoding="utf-8")
        certificate.write_text("certificate\n", encoding="utf-8")
        ca_values = {
            name: str(certificate if name in {"NODE_EXTRA_CA_CERTS", "DENO_CERT"} else bundle)
            for name in CA_ENV_NAMES
        }
        names = [*CA_ENV_NAMES, "OPENAI_API_KEY", "GITHUB_TOKEN"]
        code = (
            "import json,os;"
            f"print(json.dumps({{name:os.environ.get(name) for name in {names!r}}}))"
        )
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            checks=[{"cwd": ".", "command": f"python3 -c {shlex.quote(code)}", "timeout_seconds": 5}],
        )
        parent_values = {
            **ca_values,
            "OPENAI_API_KEY": "synthetic-openai-key",
            "GITHUB_TOKEN": "synthetic-github-token",
        }
        with patch("repoquarantine.runner._OPENSHELL_CA_ROOT", ca_root), patch.dict(
            os.environ, parent_values
        ):
            result = run_runbook(runbook, self.output())
        self.assertEqual(result["status"], "passed", result)
        check = next(item for item in result["commands"] if item["kind"] == "check")
        self.assertEqual(json.loads(check["stdout"]), {
            **ca_values,
            "OPENAI_API_KEY": None,
            "GITHUB_TOKEN": None,
        })

    def test_environment_rejects_invalid_ca_paths_for_every_variable(self):
        ca_root = self.root / "ca"
        material = ca_root / "material"
        material.mkdir(parents=True)
        outside = self.root / "outside.crt"
        outside.write_text("outside\n", encoding="utf-8")
        escaping = material / "escaping.crt"
        escaping.symlink_to(outside)
        invalid_paths = (
            material / "missing.crt",
            outside,
            material,
            escaping,
        )
        with patch("repoquarantine.runner._OPENSHELL_CA_ROOT", ca_root):
            for name in CA_ENV_NAMES:
                for path in invalid_paths:
                    with self.subTest(name=name, path=path), patch.dict(
                        os.environ, {name: str(path)}, clear=True
                    ):
                        self.assertNotIn(name, _environment(self.root / "home", self.root / "tmp"))
                with self.subTest(name=name, path="relative"), patch.dict(
                    os.environ, {name: "ca.crt"}, clear=True
                ):
                    self.assertNotIn(name, _environment(self.root / "home", self.root / "tmp"))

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
        real_urlopen = urllib.request.urlopen
        # A slow last request must not hide the answers the service already gave.
        with patch(
            "repoquarantine.runner.urllib.request.urlopen",
            side_effect=lambda request, timeout: real_urlopen(request, timeout=5),
        ):
            result = run_runbook(runbook, self.output(), health_timeout=3)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["stage"], "health")
        self.assertFalse(result["service"]["health"]["matched"])
        self.assertEqual(result["service"]["health"]["status"], 200)
        self.assertFalse(any(item["kind"] == "check" for item in result["commands"]))

    def test_service_is_cleaned_up_after_check_failure(self):
        port = unused_port()
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            checks=[{"cwd": ".", "command": "exit 9", "timeout_seconds": 5}],
            service=service_definition(port),
        )
        result = run_runbook(runbook, self.output(), health_timeout=10)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["stage"], "check")
        self.assertTrue(result["service"]["health"]["matched"])
        check = next(item for item in result["commands"] if item["kind"] == "check")
        self.assertEqual(check["exit_code"], 9)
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

    def assert_pid_gone(self, pid):
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_background_descendant_fails_fast_and_is_killed(self):
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            checks=[{
                "cwd": ".",
                "command": "sleep 30 & echo $! > background.pid",
                "timeout_seconds": 10,
            }],
        )
        output = self.output()
        result = run_runbook(runbook, output)
        check = next(item for item in result["commands"] if item["kind"] == "check")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["stage"], "check")
        self.assertTrue(check["background_descendants"])
        self.assertFalse(check["timed_out"])
        self.assertLess(check["duration_seconds"], 10)
        pid = int((output / "work/repository/background.pid").read_text(encoding="utf-8"))
        self.assert_pid_gone(pid)

    def test_timeout_kills_background_descendant_while_shell_waits(self):
        runbook = write_runbook(
            self.root,
            self.repo,
            self.commit,
            checks=[{
                "cwd": ".",
                "command": "sleep 30 & echo $! > background.pid; wait",
                "timeout_seconds": 1,
            }],
        )
        output = self.output()
        result = run_runbook(runbook, output)
        check = next(item for item in result["commands"] if item["kind"] == "check")
        self.assertEqual(result["status"], "failed")
        self.assertTrue(check["timed_out"])
        # Children are killed first, so the waiting shell may still return 0 before
        # it is killed itself. The run fails either way because it timed out.
        self.assertIn(check["exit_code"], (-9, 0))
        self.assertEqual(result["failure"]["stage"], "check")
        self.assertLess(check["duration_seconds"], 10)
        pid = int((output / "work/repository/background.pid").read_text(encoding="utf-8"))
        self.assert_pid_gone(pid)

    def test_malformed_health_response_has_structured_failure(self):
        port = unused_port()
        code = (
            "import os,socket;s=socket.socket();"
            "s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);"
            f"s.bind(('127.0.0.1',{port}));s.listen(1);c,_=s.accept();c.recv(1024);"
            "c.sendall(b'NOT-HTTP\\r\\n\\r\\n');c.close();os._exit(0)"
        )
        service = {
            "cwd": ".",
            "command": f"python3 -c {shlex.quote(code)}",
            "port": port,
            "health": {
                "method": "GET",
                "path": "/health",
                "expect_status": 200,
                "expect_body_contains": "ok",
            },
        }
        runbook = write_runbook(self.root, self.repo, self.commit, service=service)
        result = run_runbook(runbook, self.output(), health_timeout=10)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"], {
            "stage": "health",
            "message": "service health check did not match",
        })
        self.assertIn("BadStatusLine", result["service"]["health"]["error"])

    def test_unexpected_execution_exception_has_structured_failure(self):
        runbook = write_runbook(
            self.root, self.repo, self.commit, service=service_definition(unused_port())
        )
        with patch("repoquarantine.runner._health_check", side_effect=RuntimeError("boom")):
            result = run_runbook(runbook, self.output())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"], {"stage": "runner", "message": "RuntimeError: boom"})

    def test_nonzero_service_launcher_fails_despite_healthy_daemon(self):
        port = unused_port()
        server_code = (
            "import os,time\n"
            "from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer;\n"
            "launcher_pid=os.getppid()\n"
            "class H(BaseHTTPRequestHandler):\n"
            " def do_GET(self):\n"
            "  open('health-requested','w').write('requested')\n"
            "  deadline=time.monotonic()+5\n"
            "  while os.path.exists(f'/proc/{launcher_pid}') and time.monotonic()<deadline:\n"
            "   time.sleep(0.005)\n"
            "  payload=b'expected-health';self.send_response(200);"
            "self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)\n"
            " def log_message(self,*args): pass\n"
            f"ThreadingHTTPServer(('127.0.0.1',{port}),H).serve_forever()"
        )
        launcher = (
            "import os,subprocess,sys,time\n"
            f"p=subprocess.Popen([sys.executable,'-c',{server_code!r}],start_new_session=True)\n"
            "open('daemon.pid','w').write(str(p.pid))\n"
            "deadline=time.monotonic()+5\n"
            "while not os.path.exists('health-requested') and time.monotonic()<deadline:\n"
            " if p.poll() is not None: sys.exit(9)\n"
            " time.sleep(0.005)\n"
            "if not os.path.exists('health-requested'):\n"
            " p.kill();sys.exit(9)\n"
            "sys.exit(7)\n"
        )
        service = service_definition(port)
        service["command"] = f"python3 -c {shlex.quote(launcher)}"
        runbook = write_runbook(self.root, self.repo, self.commit, service=service)
        output = self.output()
        result = run_runbook(runbook, output, health_timeout=10)
        pid = int((output / "work/repository/daemon.pid").read_text(encoding="utf-8"))
        self.addCleanup(lambda: os.kill(pid, 9) if self._pid_exists(pid) else None)
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual(result["failure"], {
            "stage": "health",
            "message": "service health check did not match",
        })
        self.assertEqual(result["service"]["exit_code"], 7)
        self.assertEqual(result["service"]["health"]["error"], "service exited with 7")
        self.assertFalse(result["service"]["health"]["matched"])
        self.assert_pid_gone(pid)
        with socket.socket() as sock:
            sock.settimeout(0.2)
            self.assertNotEqual(sock.connect_ex(("127.0.0.1", port)), 0)

    def test_daemonized_service_is_killed_during_cleanup(self):
        port = unused_port()
        server_code = (
            "from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer;\n"
            "class H(BaseHTTPRequestHandler):\n"
            " def do_GET(self):\n"
            "  payload=b'expected-health';self.send_response(200);"
            "self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)\n"
            " def log_message(self,*args): pass\n"
            f"ThreadingHTTPServer(('127.0.0.1',{port}),H).serve_forever()"
        )
        launcher = (
            "import os\n"
            "if os.fork() > 0: os._exit(0)\n"
            "os.setsid()\n"
            "if os.fork() > 0: os._exit(0)\n"
            "open('daemon.pid','w').write(str(os.getpid()))\n"
            f"{server_code}\n"
        )
        service = service_definition(port)
        service["command"] = f"python3 -c {shlex.quote(launcher)}"
        runbook = write_runbook(self.root, self.repo, self.commit, service=service)
        output = self.output()
        result = run_runbook(runbook, output, health_timeout=10)
        pid = int((output / "work/repository/daemon.pid").read_text(encoding="utf-8"))
        self.addCleanup(lambda: os.kill(pid, 9) if self._pid_exists(pid) else None)
        self.assertEqual(result["status"], "passed", result)
        self.assertTrue(result["service"]["health"]["matched"])
        self.assertTrue(result["service"]["cleanup"]["attempted"])
        self.assert_pid_gone(pid)
        with socket.socket() as sock:
            sock.settimeout(0.2)
            self.assertNotEqual(sock.connect_ex(("127.0.0.1", port)), 0)

    @staticmethod
    def _pid_exists(pid):
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False


if __name__ == "__main__":
    unittest.main()
