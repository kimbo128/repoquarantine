import functools
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from repoquarantine.runbook import validate_runbook
from scripts.prepare_repo import (
    BASE_IMAGE,
    DOCKERFILE,
    PreparationError,
    generate_policies,
    generate_runbook,
    inspect_checkout,
    parse_repository,
    prepare,
)


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "prepare_repo.py"
COMMIT = "96a79b9fd859b1d0b9e2d2a6ea53803262f22a7f"
URL = "https://github.com/chalk/chalk"

FAKE_TOOLS = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import shutil
import sys

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["FAKE_COMMAND_LOG"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps([tool, *args]) + "\n")
if tool == "git":
    if args and args[0] == "init":
        shutil.copytree(os.environ["FAKE_SOURCE"], args[-1])
        raise SystemExit(0)
    if "fetch" in args and os.environ.get("FAKE_FETCH_EXIT"):
        print("fatal: could not read Username for 'https://github.com': terminal prompts disabled", file=sys.stderr)
        raise SystemExit(int(os.environ["FAKE_FETCH_EXIT"]))
    if "rev-parse" in args:
        print(os.environ["FAKE_COMMIT"])
        raise SystemExit(0)
    raise SystemExit(0)
if tool == "docker":
    raise SystemExit(int(os.environ.get("FAKE_DOCKER_EXIT", "0")))
raise SystemExit(99)
"""


class RepositoryValidationTests(unittest.TestCase):
    def test_fixed_chalk_target_is_accepted_and_commit_is_normalized(self):
        self.assertEqual(
            parse_repository(URL, COMMIT.upper()),
            ("chalk", "chalk", COMMIT),
        )

    def test_adversarial_urls_are_rejected_before_any_process_or_output(self):
        malicious = (
            "http://github.com/chalk/chalk",
            "https://github.com/chalk/chalk/",
            "https://github.com/chalk/chalk.git",
            "https://github.com/chalk/chalk/tree/main",
            "https://github.com/chalk/chalk?x=1",
            "https://github.com/chalk/chalk#readme",
            "https://user@github.com/chalk/chalk",
            "https://github.com:443/chalk/chalk",
            "https://github.com/chalk%2fother/chalk",
            "https://github.com/chalk/../secret",
            "https://github.com/chalk/other..repo",
            "https://github.com/chalk/repo;touch-PWNED",
            "https://github.com/chalk/repo$(touch-PWNED)",
            "https://github.com/chalk/repo`touch-PWNED`",
            "https://github.com/chalk/repo\nhttps://github.com/other/other",
            "git@github.com:chalk/chalk.git",
            "file:///tmp/chalk",
            "https://example.com/chalk/chalk",
            "https://github.com/-chalk/chalk",
            "https://github.com/chalk-/chalk",
            "https://github.com/chalk--chalk/chalk",
            "https://github.com/chalk/" + "a" * 101,
            "https://github.com/chalk/chalk repo",
        )
        for url in malicious:
            with self.subTest(url=url), patch("scripts.prepare_repo.subprocess.run") as run:
                with self.assertRaises(PreparationError):
                    parse_repository(url, COMMIT)
                run.assert_not_called()

    def test_commit_is_strictly_40_hex(self):
        for commit in (
            "",
            "main",
            COMMIT[:-1],
            COMMIT + "0",
            "g" * 40,
            "../" + "a" * 37,
            "a" * 39 + ";",
            "a" * 39 + "\n",
            None,
        ):
            with self.subTest(commit=commit):
                with self.assertRaisesRegex(PreparationError, "40 hexadecimal"):
                    parse_repository(URL, commit)

    def test_cli_rejects_malicious_repository_without_opening_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "must-not-exist"
            completed = subprocess.run(
                [
                    "python3",
                    str(SCRIPT),
                    "https://github.com/chalk/bad;touch-PWNED",
                    "--commit",
                    COMMIT,
                    "--out",
                    str(out),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("repository URL must be exactly", completed.stderr)
            self.assertFalse(out.exists())
            self.assertFalse((ROOT / "PWNED").exists())


class CheckoutInspectionTests(unittest.TestCase):
    def write_package(self, root, package=None):
        root = Path(root)
        if package is None:
            package = {"name": "fixture", "version": "1.0.0"}
        (root / "package.json").write_text(json.dumps(package), encoding="utf-8")
        return root

    def test_lockfile_source_is_existing_or_generated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.write_package(Path(temporary))
            self.assertEqual(inspect_checkout(root), "generated")
            (root / "package-lock.json").write_text(
                json.dumps({"lockfileVersion": 3, "packages": {}}),
                encoding="utf-8",
            )
            self.assertEqual(inspect_checkout(root), "existing")

    def test_missing_or_malformed_package_json_is_clear(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(PreparationError, "missing package.json"):
                inspect_checkout(Path(temporary))
            (Path(temporary) / "package.json").write_text("not json", encoding="utf-8")
            with self.assertRaisesRegex(PreparationError, "cannot read package.json"):
                inspect_checkout(Path(temporary))

    def test_yarn_and_pnpm_only_repositories_are_rejected(self):
        for lockfile, manager in (("yarn.lock", None), ("pnpm-lock.yaml", None), (None, "yarn@4.0.0"), (None, "pnpm@9.0.0")):
            with self.subTest(lockfile=lockfile, manager=manager), tempfile.TemporaryDirectory() as temporary:
                package = {"name": "fixture"}
                if manager:
                    package["packageManager"] = manager
                root = self.write_package(Path(temporary), package)
                if lockfile:
                    (root / lockfile).write_text("", encoding="utf-8")
                with self.assertRaisesRegex(PreparationError, "unsupported"):
                    inspect_checkout(root)

    def test_direct_and_locked_git_dependencies_are_rejected(self):
        specifications = (
            "git+https://github.com/other/dependency.git",
            "git://github.com/other/dependency.git",
            "github:other/dependency",
            "other/dependency",
            "git@github.com:other/dependency.git",
            "ssh://git@github.com/other/dependency.git",
            "https://github.com/other/dependency.git#v1.0.0",
        )
        for specifier in specifications:
            with self.subTest(specifier=specifier), tempfile.TemporaryDirectory() as temporary:
                root = self.write_package(Path(temporary), {
                    "name": "fixture",
                    "dependencies": {"dependency": specifier},
                })
                with self.assertRaisesRegex(PreparationError, "git dependencies are unsupported"):
                    inspect_checkout(root)
        with tempfile.TemporaryDirectory() as temporary:
            root = self.write_package(Path(temporary))
            (root / "package-lock.json").write_text(json.dumps({
                "lockfileVersion": 3,
                "packages": {"node_modules/dependency": {"resolved": "git+ssh://git@github.com/other/dependency.git"}},
            }), encoding="utf-8")
            with self.assertRaisesRegex(PreparationError, "git dependencies are unsupported"):
                inspect_checkout(root)
        with tempfile.TemporaryDirectory() as temporary:
            root = self.write_package(Path(temporary))
            (root / "package-lock.json").write_text(json.dumps({
                "lockfileVersion": 1,
                "dependencies": {"dependency": {"version": "git+https://github.com/other/dependency.git"}},
            }), encoding="utf-8")
            with self.assertRaisesRegex(PreparationError, "git dependencies are unsupported"):
                inspect_checkout(root)


class ArtifactTests(unittest.TestCase):
    def test_policy_diffs_change_only_the_two_github_paths(self):
        generated = generate_policies("chalk", "chalk")
        for name, content in generated.items():
            with self.subTest(name=name):
                original = (ROOT / "policies" / name).read_text(encoding="utf-8")
                expected = original.replace("/expressjs/express.git", "/chalk/chalk.git")
                self.assertEqual(content, expected)
                self.assertEqual(content.count("/chalk/chalk.git"), 2)
                self.assertNotIn("/expressjs/express.git", content)

    def test_runbook_uses_offline_ci_and_test_without_service(self):
        runbook = generate_runbook(URL, COMMIT)
        validate_runbook(runbook)
        self.assertNotIn("service", runbook)
        self.assertEqual(runbook["repository"], {"url": URL + ".git", "commit": COMMIT})
        self.assertIn("--no-preserve=mode /opt/repoquarantine/npm-cache", runbook["setup"][1]["command"])
        self.assertIn("--offline", runbook["setup"][2]["command"])
        self.assertIn("--ignore-scripts", runbook["setup"][2]["command"])
        self.assertEqual(runbook["checks"][0]["command"], "npm test")

    def test_install_scripts_are_opt_in_and_never_run_during_preparation(self):
        runbook = generate_runbook(URL, COMMIT, install_scripts=True)
        validate_runbook(runbook)
        self.assertNotIn("--ignore-scripts", runbook["setup"][2]["command"])
        self.assertIn("--offline", runbook["setup"][2]["command"])
        self.assertEqual(DOCKERFILE.count("npm ci"), DOCKERFILE.count("npm ci --ignore-scripts"))
        self.assertEqual(
            DOCKERFILE.count("npm install"),
            DOCKERFILE.count("npm install --package-lock-only --ignore-scripts"),
        )

    def test_dockerfile_derives_from_base_and_performs_real_ci_cache_fill(self):
        self.assertTrue(DOCKERFILE.startswith(f"FROM {BASE_IMAGE}\n"))
        self.assertIn("npm install --package-lock-only --ignore-scripts", DOCKERFILE)
        self.assertIn("npm ci --ignore-scripts --no-audit --no-fund --cache /opt/repoquarantine/npm-cache", DOCKERFILE)
        self.assertIn("test -d /opt/repoquarantine/npm-cache/_cacache", DOCKERFILE)
        self.assertIn('git -C /tmp/repoquarantine-source fetch --no-tags --depth=1 origin "$COMMIT"', DOCKERFILE)
        self.assertIn('"$REPOSITORY_URL"', DOCKERFILE)
        self.assertNotIn("npm ci --package-lock-only", DOCKERFILE)


class RealNpmCacheFixtureTests(unittest.TestCase):
    def test_real_ci_fills_cache_and_offline_ci_reuses_it_without_scripts(self):
        """Use only a loopback fixture server; no public package is fetched."""

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dependency = root / "dependency"
            dependency.mkdir()
            marker = root / "foreign-script-ran"
            (dependency / "package.json").write_text(json.dumps({
                "name": "rq-loopback-cache-fixture",
                "version": "1.0.0",
                "scripts": {
                    "preinstall": "node -e \"require('fs').writeFileSync(process.env.RQ_PREPARE_TEST_MARKER, 'ran')\""
                },
            }), encoding="utf-8")
            (dependency / "index.js").write_text("module.exports = 42;\n", encoding="utf-8")
            packed = subprocess.run(
                ["npm", "pack", "--ignore-scripts", "--pack-destination", str(root)],
                cwd=dependency,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(packed.returncode, 0, packed.stdout + packed.stderr)
            tarball = root / "rq-loopback-cache-fixture-1.0.0.tgz"
            self.assertTrue(tarball.is_file())

            class QuietHandler(http.server.SimpleHTTPRequestHandler):
                def log_message(self, *args):
                    pass

            handler = functools.partial(QuietHandler, directory=root)
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            app = root / "app"
            app.mkdir()
            cache = root / "npm-cache"
            env = os.environ.copy()
            env.update({"CI": "1", "NO_UPDATE_NOTIFIER": "1", "RQ_PREPARE_TEST_MARKER": str(marker)})

            def npm(*arguments):
                return subprocess.run(
                    ["npm", *arguments, "--no-audit", "--no-fund", "--cache", str(cache)],
                    cwd=app,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )

            try:
                url = f"http://127.0.0.1:{server.server_port}/{tarball.name}"
                (app / "package.json").write_text(json.dumps({
                    "name": "cache-consumer",
                    "version": "1.0.0",
                    "dependencies": {"rq-loopback-cache-fixture": url},
                    "scripts": {"preinstall": "node -e \"require('fs').writeFileSync(process.env.RQ_PREPARE_TEST_MARKER, 'ran')\""},
                }), encoding="utf-8")
                locked = npm("install", "--package-lock-only", "--ignore-scripts")
                self.assertEqual(locked.returncode, 0, locked.stdout + locked.stderr)
                installed = npm("ci", "--ignore-scripts")
                self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
                self.assertTrue((app / "node_modules" / "rq-loopback-cache-fixture" / "index.js").is_file())
                self.assertTrue(list((cache / "_cacache" / "content-v2").rglob("*")))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

            shutil.rmtree(app / "node_modules")
            offline = npm("ci", "--ignore-scripts", "--offline")
            self.assertEqual(offline.returncode, 0, offline.stdout + offline.stderr)
            self.assertTrue((app / "node_modules" / "rq-loopback-cache-fixture" / "index.js").is_file())
            self.assertFalse(marker.exists(), "npm lifecycle scripts must not execute")


class CommandLinePreparationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        fake = self.bin / "fake_tool.py"
        fake.write_text(FAKE_TOOLS, encoding="utf-8")
        fake.chmod(0o755)
        for tool in ("git", "docker"):
            (self.bin / tool).symlink_to(fake.name)
        self.source = self.root / "fixture"
        self.source.mkdir()
        (self.source / "package.json").write_text(json.dumps({
            "name": "offline-fixture",
            "version": "1.0.0",
            "scripts": {"preinstall": "touch FOREIGN-CODE-RAN", "test": "node --test"},
        }), encoding="utf-8")
        self.env = os.environ.copy()
        self.env.update({
            "PATH": str(self.bin) + os.pathsep + self.env["PATH"],
            "FAKE_COMMAND_LOG": str(self.root / "commands.jsonl"),
            "FAKE_SOURCE": str(self.source),
            "FAKE_COMMIT": COMMIT,
        })

    def tearDown(self):
        self.temporary.cleanup()

    def run_cli(self, out, env=None):
        return subprocess.run(
            ["python3", str(SCRIPT), URL, "--commit", COMMIT, "--out", str(out)],
            cwd=ROOT,
            env=env or self.env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def calls(self):
        path = self.root / "commands.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_generated_lockfile_success_and_safe_argument_boundaries(self):
        out = self.root / "prepared" / "chalk"
        completed = self.run_cli(out)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("Lockfile: generated (upstream had no package-lock.json)", completed.stdout)
        self.assertIn("Cache: filled by real npm ci --ignore-scripts", completed.stdout)
        self.assertIn("Live OpenShell test: not run", completed.stdout)
        metadata = json.loads((out / "preparation.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["lockfile_source"], "generated")
        self.assertEqual(metadata["base_image"], BASE_IMAGE)
        self.assertEqual(metadata["live_openshell_test"], "not run")
        validate_runbook(json.loads((out / "runbook.json").read_text(encoding="utf-8")))
        docker = next(call for call in self.calls() if call[0] == "docker")
        self.assertIn(f"REPOSITORY_URL={URL}", docker)
        self.assertIn(f"COMMIT={COMMIT}", docker)
        self.assertEqual(docker[docker.index("--tag") + 1], metadata["image"])
        self.assertNotIn("sh", docker)
        self.assertFalse((ROOT / "FOREIGN-CODE-RAN").exists())
        next_steps = (out / "NEXT_STEPS.md").read_text(encoding="utf-8")
        for word in ("prover", "Scout", "Verifier", "RunReceipt", "Live OpenShell test: not run"):
            self.assertIn(word, next_steps)

    def test_existing_lockfile_is_reported_and_preserved_in_runbook(self):
        lock = {"lockfileVersion": 3, "packages": {"": {"name": "offline-fixture", "version": "1.0.0"}}}
        (self.source / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
        out = self.root / "existing"
        completed = self.run_cli(out)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("Lockfile: existing (upstream package-lock.json)", completed.stdout)
        metadata = json.loads((out / "preparation.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["lockfile_source"], "existing")
        runbook = json.loads((out / "runbook.json").read_text(encoding="utf-8"))
        self.assertEqual(runbook["setup"][0]["command"], "cp /opt/repoquarantine/repository/package-lock.json ./package-lock.json")

    def test_private_repository_failure_is_clear_and_leaves_no_output(self):
        env = self.env.copy()
        env["FAKE_FETCH_EXIT"] = "128"
        out = self.root / "private"
        completed = self.run_cli(out, env)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("private repositories are unsupported", completed.stderr)
        self.assertIn("terminal prompts disabled", completed.stderr)
        self.assertFalse(out.exists())
        self.assertFalse(any(call[0] == "docker" for call in self.calls()))

    def test_docker_npm_failure_is_clear_and_leaves_no_partial_artifacts(self):
        env = self.env.copy()
        env["FAKE_DOCKER_EXIT"] = "1"
        out = self.root / "failed"
        completed = self.run_cli(out, env)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("Docker image preparation", completed.stderr)
        self.assertIn("npm install/ci failures are unsupported", completed.stderr)
        self.assertFalse(out.exists())
        self.assertEqual(list((self.root / "failed-parent").glob("*")) if (self.root / "failed-parent").exists() else [], [])

    def test_existing_output_is_never_overwritten(self):
        out = self.root / "existing-output"
        out.mkdir()
        marker = out / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        completed = self.run_cli(out)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("output path already exists", completed.stderr)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
