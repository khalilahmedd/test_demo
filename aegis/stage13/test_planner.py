"""Offline smoke tests for discovery, redaction and deterministic planning."""
import json
import tempfile
import unittest
from pathlib import Path
from kalil_planner import discover, propose, write_outputs, safe_path


class PlannerTests(unittest.TestCase):
    def test_openapi(self):
        sample = Path(__file__).with_name("sample-openapi.json")
        ops = discover(sample, "openapi")
        self.assertEqual(len(ops), 2)
        self.assertTrue(all(o.path.startswith("/") for o in ops))
        plans = [case for op in ops for case in propose(op)]
        self.assertGreaterEqual(len(plans), 10)
        self.assertTrue(all(p["execution_status"] == "NOT_EXECUTED" for p in plans))
        self.assertTrue(all(p["approval_required"] for p in plans))
        self.assertTrue(any(p["rule_id"] == "BOLA-001" for p in plans))
        with tempfile.TemporaryDirectory() as root:
            write_outputs(ops, Path(root))
            data = json.loads((Path(root) / "plan.json").read_text())
            self.assertEqual(data["operation_count"], 2)
            self.assertEqual(data["scenario_count"], len(plans))
            self.assertTrue((Path(root) / "endpoints.json").is_file())
            self.assertTrue((Path(root) / "plan.csv").is_file())
            self.assertTrue((Path(root) / "coverage.md").is_file())

    def test_sensitive_query_values_never_persisted(self):
        url = "https://example.test/path/to/customer?token=SECRET_TOKEN_VALUE&id=2#secret"
        self.assertEqual(safe_path(url), "/path/to/customer")
        self.assertNotIn("SECRET_TOKEN_VALUE", safe_path(url))

    def test_rejected_xml_entity(self):
        from kalil_planner import wsdl_operations
        with self.assertRaises(ValueError):
            wsdl_operations('<!DOCTYPE root [<!ENTITY x SYSTEM "file:///etc/passwd">]><root/>')

    def test_idempotent_candidate_ids(self):
        sample = Path(__file__).with_name("sample-openapi.json")
        first = [p["id"] for op in discover(sample,"openapi") for p in propose(op)]
        second = [p["id"] for op in discover(sample,"openapi") for p in propose(op)]
        self.assertEqual(first,second)


if __name__ == "__main__":
    unittest.main()
