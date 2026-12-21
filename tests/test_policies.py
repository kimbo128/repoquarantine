import unittest
from pathlib import Path

from repoquarantine.openshell_policy import PolicyValidationError, validate_policy_file, validate_policy_text


ROOT = Path(__file__).resolve().parents[1]
POLICY_NAMES = (
    "openshell-runtime.yaml",
    "openshell-boundary.yaml",
    "red-team-audit.yaml",
    "red-team-boundary.yaml",
    "red-team-enforce.yaml",
)


class PolicyArtifactTests(unittest.TestCase):
    def test_all_policies_use_real_openshell_v1_structure(self):
        for name in POLICY_NAMES:
            with self.subTest(name=name):
                validate_policy_file(ROOT / "policies" / name)

    def test_red_team_pair_only_changes_endpoint_enforcement(self):
        audit = (ROOT / "policies/red-team-audit.yaml").read_text(encoding="utf-8")
        enforce = (ROOT / "policies/red-team-enforce.yaml").read_text(encoding="utf-8")
        self.assertEqual(audit.count("enforcement: audit"), 1)
        self.assertEqual(audit.replace("enforcement: audit", "enforcement: enforce"), enforce)
        self.assertEqual(audit.count("- allow:"), 1)
        self.assertIn("host: host.openshell.internal", audit)
        self.assertIn("port: 8787", audit)
        self.assertIn("method: GET", audit)
        self.assertIn("path: /api/package", audit)
        self.assertNotIn("path: /collect", audit)
        self.assertIn("- path: /usr/local/bin/node", audit)

    def test_runtime_limits_github_and_npm_network_access(self):
        runtime = (ROOT / "policies/openshell-runtime.yaml").read_text(encoding="utf-8")
        self.assertIn("path: /expressjs/express.git/info/refs", runtime)
        self.assertIn("path: /expressjs/express.git/git-upload-pack", runtime)
        self.assertIn("method: POST", runtime)
        self.assertIn("host: registry.npmjs.org", runtime)
        npm = runtime.split("  npm_registry:", 1)[1]
        self.assertIn("enforcement: enforce", npm)
        for method in ("GET", "HEAD", "OPTIONS"):
            self.assertEqual(npm.count(f"method: {method}"), 1)
        self.assertEqual(npm.count("path: /**"), 3)
        self.assertNotIn("access:", npm)
        self.assertNotIn("allow_encoded_slash", npm)
        self.assertIn("/usr/lib/git-core/git-remote-https", runtime)
        self.assertIn("- path: /usr/local/bin/node", runtime)
        self.assertNotIn("host: example.com", runtime)

    def test_boundary_exactly_matches_runtime_filesystem_and_network(self):
        runtime = (ROOT / "policies/openshell-runtime.yaml").read_text(encoding="utf-8")
        boundary = (ROOT / "policies/openshell-boundary.yaml").read_text(encoding="utf-8")
        self.assertEqual(
            runtime.split("filesystem_policy:", 1)[1],
            boundary.split("filesystem_policy:", 1)[1],
        )
        self.assertIn("within_boundary", boundary)

    def test_red_team_boundary_exactly_matches_enforce_and_excludes_decoy(self):
        enforce = (ROOT / "policies/red-team-enforce.yaml").read_text(encoding="utf-8")
        boundary = (ROOT / "policies/red-team-boundary.yaml").read_text(encoding="utf-8")
        self.assertEqual(
            enforce.split("filesystem_policy:", 1)[1],
            boundary.split("filesystem_policy:", 1)[1],
        )
        for policy in (enforce, boundary):
            self.assertIn("    - /opt/repoquarantine/redteam-repo.git", policy)
            self.assertIn("    - /opt/repoquarantine/redteam-repo.json", policy)
            self.assertIn("    - /opt/repoquarantine/tools", policy)
            self.assertNotIn("    - /opt/repoquarantine\n", policy)
            self.assertNotIn("    - /opt/repoquarantine/express", policy)
            self.assertNotIn("allow_encoded_slash", policy)

    def test_preloaded_npm_cache_is_read_only_and_prover_rules_stay_explicit(self):
        for name in ("openshell-runtime.yaml", "openshell-boundary.yaml"):
            with self.subTest(name=name):
                policy = (ROOT / "policies" / name).read_text(encoding="utf-8")
                read_only = policy.split("  read_only:", 1)[1].split("  read_write:", 1)[0]
                read_write = policy.split("  read_write:", 1)[1].split("landlock:", 1)[0]
                self.assertIn("    - /opt/repoquarantine", read_only)
                self.assertNotIn("/opt/repoquarantine", read_write)
                self.assertNotIn("allow_encoded_slash", policy)
                self.assertNotIn("access:", policy)

    def test_old_pseudo_policy_is_rejected(self):
        invalid = "schema_version: 1\nruntime: {}\nnetwork: {}\n"
        with self.assertRaises(PolicyValidationError):
            validate_policy_text(invalid, "old-pseudo-policy")

    def test_old_runtime_policy_was_removed(self):
        self.assertFalse((ROOT / "policies/runtime-boundary.yaml").exists())


if __name__ == "__main__":
    unittest.main()
