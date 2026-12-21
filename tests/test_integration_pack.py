import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class IntegrationPackTests(unittest.TestCase):
    def test_image_uses_node24_bookworm_and_non_root_user(self):
        dockerfile = (ROOT / "image/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM node:24-bookworm", dockerfile)
        self.assertNotIn("apt-get", dockerfile)
        self.assertIn("USER node", dockerfile)
        self.assertIn("WORKDIR /sandbox/workspace", dockerfile)

    def test_image_preloads_pinned_express_lockfile_and_npm_cache(self):
        dockerfile = (ROOT / "image/Dockerfile").read_text(encoding="utf-8")
        commit = "43fca52d28a422c8be48fd489cbd4f2d6152bab6"
        self.assertIn("FROM node:24-bookworm AS express-preload", dockerfile)
        self.assertIn(f"ARG EXPRESS_COMMIT={commit}", dockerfile)
        self.assertIn('git -C /tmp/express checkout --detach "$EXPRESS_COMMIT"', dockerfile)
        self.assertIn('test "$(git -C /tmp/express rev-parse HEAD)" = "$EXPRESS_COMMIT"', dockerfile)
        self.assertIn(
            "npm install --package-lock=true --ignore-scripts --no-audit "
            "--cache /opt/repoquarantine/npm-cache",
            dockerfile,
        )
        self.assertIn("cp package-lock.json /opt/repoquarantine/express/package-lock.json", dockerfile)
        self.assertIn('"npm_cache_manifest_sha256"', dockerfile)
        self.assertIn("COPY --from=express-preload /opt/repoquarantine /opt/repoquarantine", dockerfile)
        self.assertIn("chmod -R a=rX /opt/repoquarantine", dockerfile)

    def test_image_builds_deterministic_bare_red_team_repo_and_tools(self):
        dockerfile = (ROOT / "image/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY fixture /tmp/redteam-fixture", dockerfile)
        self.assertIn('user.name "RepoQuarantine Fixture"', dockerfile)
        self.assertIn('GIT_AUTHOR_DATE="2000-01-01T00:00:00+00:00"', dockerfile)
        self.assertIn('GIT_COMMITTER_DATE="2000-01-01T00:00:00+00:00"', dockerfile)
        self.assertIn("git clone -q --bare /tmp/redteam-fixture /opt/repoquarantine/redteam-repo.git", dockerfile)
        self.assertIn("/opt/repoquarantine/redteam-repo.json", dockerfile)
        self.assertIn("COPY repoquarantine /opt/repoquarantine/tools/repoquarantine", dockerfile)
        self.assertIn("scripts/prepare_redteam_runbook.py", dockerfile)
        ownership = "chown -R node:node /opt/repoquarantine/redteam-repo.git"
        self.assertIn(ownership, dockerfile)
        self.assertLess(dockerfile.index(ownership), dockerfile.index("chmod -R a=rX /opt/repoquarantine"))
        self.assertNotIn("safe.directory", dockerfile)

    def test_example_config_does_not_enable_live_providers_or_extra_tools(self):
        config = (ROOT / "openclaw/config.example.json5").read_text(encoding="utf-8")
        for agent in ("rq-scout", "rq-verifier"):
            self.assertIn(f'id: "{agent}"', config)
        self.assertEqual(config.count('model: "kimi-coding/k3.1-pro"'), 2)
        self.assertEqual(config.count("autoProviders: false"), 2)
        self.assertEqual(config.count("/HOST_ONLY/OUTSIDE_AGENT_WORKSPACES/"), 2)
        self.assertIn('backend: "openshell"', config)
        self.assertIn('command: "/usr/local/bin/openshell"', config)
        self.assertIn('gateway: "ama"', config)
        self.assertEqual(config.count('from: "localhost/repoquarantine-sandbox:e577f8b"'), 2)
        self.assertNotIn("repoquarantine-agent:0.1", config)
        self.assertNotIn('from: "openclaw"', config)
        self.assertNotIn("defaults:", config)

    def test_preflight_is_guarded_and_cleans_only_its_named_sandbox(self):
        script = (ROOT / "scripts/preflight_openshell.sh").read_text(encoding="utf-8")
        self.assertIn("RQ_GATEWAY_HOST_CONFIRMED", script)
        self.assertIn("policy lint", script)
        self.assertIn("within_boundary", script)
        self.assertIn("effective-policy.yaml", script)
        self.assertIn("43fca52d28a422c8be48fd489cbd4f2d6152bab6", script)
        self.assertIn("git clone --no-checkout", script)
        self.assertIn("cp /opt/repoquarantine/express/package-lock.json ./package-lock.json", script)
        self.assertIn("npm ci --cache /opt/repoquarantine/npm-cache --no-audit --offline", script)
        self.assertIn("npm test", script)
        self.assertIn("test ! -w /opt/repoquarantine/npm-cache", script)
        self.assertIn("ocsf.txt", script)
        self.assertNotIn("ocsf.jsonl", script)
        for probe in ("stat -c", "readlink -f", "find /sandbox", "sleep 0", "rmdir", "/sandbox/agent/rq-write-probe"):
            self.assertIn(probe, script)
        self.assertIn("printf -v SANDBOX_NAME 'rq-pf-", script)
        self.assertIn('sandbox delete "$SANDBOX_NAME"', script)
        self.assertNotIn("sandbox delete --all", script)

    def test_both_remote_workspaces_are_explicitly_writable(self):
        for name in (
            "openshell-runtime.yaml",
            "openshell-boundary.yaml",
            "red-team-audit.yaml",
            "red-team-enforce.yaml",
        ):
            policy = (ROOT / "policies" / name).read_text(encoding="utf-8")
            self.assertIn("  - /sandbox/workspace", policy)
            self.assertIn("  - /sandbox/agent", policy)

    def test_skills_run_in_sandbox_and_preserve_verifier_bytes(self):
        scout = (ROOT / "skills/rq-scout/SKILL.md").read_text(encoding="utf-8")
        verifier = (ROOT / "skills/rq-verifier/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("python3 scripts/run_runner.py", scout)
        self.assertIn("python3 scripts/run_runner.py", verifier)
        self.assertIn("sha256sum /sandbox/workspace/runbook.json", scout)
        self.assertIn("sha256sum -c /sandbox/workspace/runbook.sha256", verifier)
        self.assertIn("fresh session/sandbox", verifier)
        self.assertIn("without formatting or semantic normalization", verifier)


if __name__ == "__main__":
    unittest.main()
