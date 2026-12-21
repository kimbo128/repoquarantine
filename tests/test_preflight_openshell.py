import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = ROOT / "scripts/preflight_openshell.sh"
IMAGE = "localhost/repoquarantine-sandbox:e577f8b"

FAKE_CLI = """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
tool = Path(sys.argv[0]).name
with open(os.environ["FAKE_COMMAND_LOG"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps([tool, *args]) + "\\n")

if args == ["--version"]:
    print(f"{tool} 0.1.12")
    raise SystemExit(0)
if tool == "docker" and args and args[0] == "run":
    raise SystemExit(0)
if tool == "openshell-prover" and args and args[0] == "check":
    output = os.environ.get("FAKE_PROVER_OUTPUT", "")
    if output:
        print(output)
    raise SystemExit(int(os.environ.get("FAKE_PROVER_EXIT", "0")))
if tool == "openshell":
    if args == ["status"]:
        raise SystemExit(0)
    if len(args) == 3 and args[:2] == ["policy", "lint"]:
        raise SystemExit(0)
    if len(args) == 3 and args[:2] == ["policy", "get"]:
        print("version: 1")
        raise SystemExit(0)
    if len(args) == 2 and args[0] == "logs":
        print("shorthand OCSF: denied network activity")
        raise SystemExit(0)
    if len(args) >= 2 and args[0] == "sandbox":
        if args[1] in ("create", "delete"):
            raise SystemExit(0)
        if args[1] == "exec" and len(args) >= 5 and args[3] == "--":
            command = args[4:]
            if command == ["id", "-u"] or command == ["id", "-g"]:
                print("1000")
                raise SystemExit(0)
            if command and command[0] == "curl":
                raise SystemExit(1)
            raise SystemExit(0)
raise SystemExit(f"unexpected fake CLI invocation: {tool} {args!r}")
"""


class PreflightOpenShellTests(unittest.TestCase):
    def run_preflight(self, root, prover_output, prover_exit=0):
        root = Path(root)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        fake_cli = bin_dir / "fake_cli.py"
        fake_cli.write_text(FAKE_CLI, encoding="utf-8")
        fake_cli.chmod(0o755)
        for name in ("openshell", "openshell-prover", "docker"):
            (bin_dir / name).symlink_to(fake_cli.name)
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{bin_dir}:{env['PATH']}",
                "RQ_GATEWAY_HOST_CONFIRMED": "1",
                "TMPDIR": str(root),
                "FAKE_COMMAND_LOG": str(root / "commands.jsonl"),
                "FAKE_PROVER_OUTPUT": prover_output,
                "FAKE_PROVER_EXIT": str(prover_exit),
            }
        )
        completed = subprocess.run(
            ["bash", str(PREFLIGHT)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        command_log = root / "commands.jsonl"
        calls = []
        if command_log.exists():
            calls = [json.loads(line) for line in command_log.read_text(encoding="utf-8").splitlines()]
        return completed, calls

    def test_exact_cli_contract_and_shorthand_ocsf_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            completed, calls = self.run_preflight(temporary, "result: within_boundary")
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

            check = next(call for call in calls if call[:2] == ["openshell-prover", "check"])
            self.assertEqual(
                check,
                [
                    "openshell-prover",
                    "check",
                    "--boundary",
                    str(ROOT / "policies/openshell-boundary.yaml"),
                    str(ROOT / "policies/openshell-runtime.yaml"),
                ],
            )
            self.assertFalse(any(call[:2] == ["openshell-prover", "prove"] for call in calls))

            create = next(call for call in calls if call[:3] == ["openshell", "sandbox", "create"])
            sandbox_name = create[create.index("--name") + 1]
            self.assertLessEqual(len(sandbox_name), 19)
            self.assertRegex(sandbox_name, r"^rq-pf-[0-9a-f]{12}$")
            self.assertEqual(create[create.index("--from") + 1], IMAGE)
            self.assertNotIn("--image", create)
            self.assertIn(["openshell", "policy", "get", sandbox_name], calls)
            self.assertIn(["openshell", "logs", sandbox_name], calls)
            self.assertIn(["openshell", "sandbox", "delete", sandbox_name], calls)
            self.assertFalse(any(call[:2] == ["openshell", "sandbox"] and "logs" in call for call in calls))

            evidence_dirs = list(Path(temporary).glob("rq-preflight-evidence.*"))
            self.assertEqual(len(evidence_dirs), 1)
            self.assertEqual((evidence_dirs[0] / "effective-policy.yaml").read_text(encoding="utf-8"), "version: 1\n")
            self.assertIn(
                "shorthand OCSF",
                (evidence_dirs[0] / "ocsf.txt").read_text(encoding="utf-8"),
            )
            self.assertFalse((evidence_dirs[0] / "ocsf.jsonl").exists())

    def test_every_non_within_boundary_or_error_result_fails_closed(self):
        cases = (
            ("unsupported", "result: unsupported\nreason: authority outside initial model", 0),
            ("inconclusive", "result: inconclusive", 0),
            ("error", "result: error", 1),
            ("within_boundary_with_error_exit", "result: within_boundary", 1),
            ("substring_only", "diagnostic: within_boundary", 0),
            ("ambiguous_results", "result: within_boundary\nresult: unsupported", 0),
        )
        for label, output, exit_code in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                completed, calls = self.run_preflight(temporary, output, exit_code)
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn(output.splitlines()[0], completed.stdout + completed.stderr)
                self.assertFalse(any(call[:3] == ["openshell", "sandbox", "create"] for call in calls))


if __name__ == "__main__":
    unittest.main()
