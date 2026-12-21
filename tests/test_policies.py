import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PolicyArtifactTests(unittest.TestCase):
    def test_red_team_pair_only_changes_collector_mode(self):
        audit = (ROOT / "policies/red-team-audit.yaml").read_text(encoding="utf-8")
        enforce = (ROOT / "policies/red-team-enforce.yaml").read_text(encoding="utf-8")
        self.assertEqual(audit.count("mode: audit"), 1)
        self.assertEqual(audit.replace("mode: audit", "mode: enforce"), enforce)
        self.assertIn("paths: [/api/package]", audit)
        self.assertNotIn("paths: [/collect]", audit)

    def test_fixed_boundary_requirements_and_unverified_paths(self):
        for name in ("runtime-boundary.yaml", "red-team-audit.yaml", "red-team-enforce.yaml"):
            value = (ROOT / "policies" / name).read_text(encoding="utf-8")
            self.assertIn("landlock: hard_requirement", value)
            self.assertIn("root: false", value)
            self.assertIn("provider_credentials: []", value)
            self.assertIn("generic_internet: false", value)
            self.assertIn("VERIFY IN EVENTUAL IMAGE", value)
            self.assertIn("NOT LIVE-TESTED", value)


if __name__ == "__main__":
    unittest.main()
