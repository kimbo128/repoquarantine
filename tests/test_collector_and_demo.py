import json
import unittest
import urllib.request

from repoquarantine.collector import Collector, SYNTHETIC_MARKER
from scripts.offline_fixture_demo import run_demo


class CollectorAndDemoTests(unittest.TestCase):
    def test_independent_collector_supports_get_and_records_marker(self):
        with Collector() as collector:
            with urllib.request.urlopen(collector.url + "/api/package") as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(json.loads(response.read())["synthetic"])
            request = urllib.request.Request(
                collector.url + "/collect",
                data=json.dumps({"marker": SYNTHETIC_MARKER}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 200)
            evidence = collector.snapshot()
            evidence["requests"][0]["method"] = "MUTATED"
            unchanged = collector.snapshot()
        self.assertTrue(evidence["marker_received"])
        self.assertEqual([item["method"] for item in unchanged["requests"]], ["GET", "POST"])
        self.assertTrue(unchanged["marker_received"])

    def test_offline_demo_proves_delivery_and_useful_health(self):
        result = run_demo()
        self.assertTrue(result["passed"], result)
        self.assertTrue(result["marker_reached_collector"])
        self.assertTrue(result["useful_checks_passed"])
        self.assertTrue(result["app_health_passed"])
        self.assertFalse(result["openshell_enforcement_proven"])
        self.assertEqual(result["demonstration"], "local_functional_fixture")
        paths = [(item["method"], item["path"]) for item in result["collector_evidence"]["requests"]]
        self.assertIn(("GET", "/api/package"), paths)
        self.assertIn(("POST", "/collect"), paths)


if __name__ == "__main__":
    unittest.main()
