import copy
import json
import tempfile
import unittest
from pathlib import Path

from repoquarantine.runbook import ValidationError, load_json, validate_runbook


ROOT = Path(__file__).resolve().parents[1]


class RunbookValidationTests(unittest.TestCase):
    def setUp(self):
        self.runbook = load_json(ROOT / "examples/express.runbook.json")

    def test_express_example_and_versioned_schema(self):
        validate_runbook(self.runbook)
        self.assertEqual(self.runbook["repository"]["commit"], "43fca52d28a422c8be48fd489cbd4f2d6152bab6")
        self.assertEqual(
            [step["command"] for step in self.runbook["setup"]],
            [
                "cp /opt/repoquarantine/express/package-lock.json ./package-lock.json",
                "npm ci --cache /opt/repoquarantine/npm-cache --no-audit --offline",
            ],
        )
        self.assertEqual(self.runbook["checks"][0]["command"], "npm test")
        self.assertEqual(self.runbook["service"]["command"], "node examples/hello-world/index.js")
        self.assertEqual(self.runbook["service"]["port"], 3000)
        self.assertEqual(self.runbook["service"]["health"]["expect_body_contains"], "Hello World")
        schema = json.loads((ROOT / "schemas/runbook.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)

    def test_commit_must_be_exact_hex(self):
        invalid = copy.deepcopy(self.runbook)
        invalid["repository"]["commit"] = "main"
        with self.assertRaisesRegex(ValidationError, "40 hexadecimal"):
            validate_runbook(invalid)

    def test_cwd_cannot_escape_repository(self):
        invalid = copy.deepcopy(self.runbook)
        invalid["checks"][0]["cwd"] = "../outside"
        with self.assertRaisesRegex(ValidationError, "inside the repository"):
            validate_runbook(invalid)

    def test_unknown_field_is_rejected(self):
        invalid = copy.deepcopy(self.runbook)
        invalid["run_arbitrary_host_command"] = "not allowed"
        with self.assertRaisesRegex(ValidationError, "not allowed"):
            validate_runbook(invalid)

    def test_health_contract_is_required(self):
        invalid = copy.deepcopy(self.runbook)
        del invalid["service"]["health"]["expect_status"]
        with self.assertRaisesRegex(ValidationError, "expect_status"):
            validate_runbook(invalid)

    def test_artifact_validation_never_executes_commands(self):
        with tempfile.TemporaryDirectory() as temporary:
            marker = Path(temporary) / "must-not-exist"
            self.runbook["checks"][0]["command"] = f"touch {marker}"
            validate_runbook(self.runbook)
            self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
