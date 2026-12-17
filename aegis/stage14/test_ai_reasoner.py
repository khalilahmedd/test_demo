"""Stage14 read-only AI validation smoke tests; no network or DB required."""
import os
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from ai_reasoner import (_settings, _validate_scenario, _extract_response,
                         _sanitized_path)


class Qwen3SafetyTests(unittest.TestCase):
    def setUp(self):
        self.allowed = {"operation-1":{"method":"GET","path":"/accounts/{id}"}}
        self.valid = {
            "operation_id":"operation-1",
            "title":"Cross-identity account authorization",
            "category":"Authorization",
            "priority":"high",
            "baseline":{"method":"GET","path":"/accounts/{id}"},
            "variation":{"path_identifier":"{{OTHER_TEST_ID}}"},
            "expected_secure_behavior":"Cross-account access is denied",
            "verification":"Check ownership and unchanged business state",
            "prerequisites":["Two isolated test identities"],
        }

    def test_ai_off_by_default(self):
        with patch.dict(os.environ, {"KALIL_QWEN_ENABLED":"false"}, clear=False):
            with self.assertRaises(HTTPException) as error:
                _settings()
            self.assertEqual(error.exception.status_code,503)

    def test_reject_external_inference_url(self):
        with patch.dict(os.environ, {"KALIL_QWEN_ENABLED":"true",
                                     "KALIL_QWEN_URL":"http://external.example:8080"}):
            with self.assertRaises(HTTPException) as error:
                _settings()
            self.assertEqual(error.exception.status_code,503)

    def test_reject_unrecognized_operation(self):
        v=dict(self.valid,operation_id="unrelated")
        self.assertIsNone(_validate_scenario(v,self.allowed))

    def test_reject_rewritten_target(self):
        v=dict(self.valid,baseline={"method":"GET","path":"/admin/secret"})
        self.assertIsNone(_validate_scenario(v,self.allowed))

    def test_reject_invalid_priority(self):
        v=dict(self.valid,priority="maximum")
        self.assertIsNone(_validate_scenario(v,self.allowed))

    def test_valid_candidate_remains_draft(self):
        row=_validate_scenario(self.valid,self.allowed)
        self.assertEqual(row["rule_id"][:6],"QWEN3-")
        self.assertEqual(row["operation_id"],"operation-1")
        self.assertEqual(row["variation"],{"path_identifier":"{{OTHER_TEST_ID}}"})

    def test_id_path_sanitization(self):
        self.assertEqual(_sanitized_path("/accounts/123456?token=never-share"),
                         "/accounts/{id}")

    def test_reject_non_json_model_response(self):
        with self.assertRaises(HTTPException) as error:
            _extract_response({"choices":[{"message":{"content":"not json"}}]})
        self.assertEqual(error.exception.status_code,502)


if __name__=="__main__":
    unittest.main()
