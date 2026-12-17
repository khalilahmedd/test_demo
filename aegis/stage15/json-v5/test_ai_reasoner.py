"""Offline contract and transport tests. All inference HTTP calls are mocked."""
import copy
import json
import socket
import sys
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
sys.path.insert(0, "/app")
import ai_reasoner as gateway
from fastapi import HTTPException

OPS = [
    {"operation_id":"scope-one", "application_id":"app", "method":"GET",
     "path":"/status/one", "name":"Status one", "surface":"rest"},
    {"operation_id":"scope-two", "application_id":"app", "method":"POST",
     "path":"/status/two", "name":"Status two", "surface":"rest"},
]

def draft():
    return {
        "title":"Review documented response schema",
        "category":"Protocol security", "priority":"low",
        "variation_description":"Review a local fixture against its documented contract.",
        "expected_secure_behavior":"Match the documented response schema.",
        "verification":"Compare the fixture with the documented contract.",
        "prerequisites":["Local fixture only"],
    }

def drafts(count=2):
    return {"op_" + str(index+1):draft() for index in range(count)}

def wire_response(finish="stop", content=None):
    return {
        "choices":[{"finish_reason":finish, "message":{
            "content":json.dumps(drafts()) if content is None else content}}],
        "usage":{"prompt_tokens":120, "completion_tokens":300, "total_tokens":420},
    }

class Response:
    def __init__(self, value):
        self.content = value if isinstance(value, bytes) else json.dumps(value).encode()
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, limit): return self.content[:limit]

class ContractTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(gateway.os.environ, {
            "KALIL_QWEN_ENABLED":"true",
            "KALIL_QWEN_URL":gateway.DEFAULT_ENDPOINT,
            "KALIL_QWEN_MODEL":gateway.MODEL_ALIAS})
        env.start()
        self.addCleanup(env.stop)
        self.slot = threading.BoundedSemaphore(1)
        slot_patch = patch.object(gateway, "INFERENCE_SLOT", self.slot)
        slot_patch.start()
        self.addCleanup(slot_patch.stop)
        self.bindings = gateway._operation_bindings(OPS)

    def assert_released_once(self):
        self.assertTrue(self.slot.acquire(blocking=False))
        self.assertFalse(self.slot.acquire(blocking=False))
        self.slot.release()

    def assert_contract_reject(self, value, reason):
        with self.assertRaises(HTTPException) as cm:
            gateway._validate_batch(value, self.bindings, "fixture-request")
        self.assertEqual(cm.exception.status_code, 502)
        self.assertIn(reason, cm.exception.detail)

    def test_success_uses_schema_and_cpu_budget(self):
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = Response(wire_response())
            result = gateway._call_qwen(self.bindings, "fixture-request")
            args, kwargs = factory.return_value.open.call_args
            body = json.loads(args[0].data)
            self.assertEqual(kwargs["timeout"], 480)
            self.assertEqual(body["max_tokens"], 1200)
            self.assertFalse(body["chat_template_kwargs"]["enable_thinking"])
            fmt = body["response_format"]
            self.assertEqual(fmt["type"], "json_schema")
            schema = fmt["json_schema"]["schema"]
            self.assertEqual(set(schema["required"]), {"op_1","op_2"})
            self.assertFalse(schema["additionalProperties"])
            for spec in schema["properties"].values():
                self.assertFalse(spec["additionalProperties"])
                self.assertEqual(set(spec["properties"]), set(spec["required"]))
            model_input = json.loads(body["messages"][1]["content"])
            self.assertEqual([op["key"] for op in model_input["operations"]], ["op_1","op_2"])
            self.assertNotIn("scope-one", body["messages"][1]["content"])
            self.assertEqual(set(result), {"op_1","op_2"})
        self.assert_released_once()

    def test_valid_drafts_use_only_trusted_scope(self):
        result = gateway._validate_batch(drafts(), self.bindings, "fixture-request")
        self.assertEqual(len(result), 2)
        for item, operation in zip(result, OPS):
            self.assertEqual(item["operation_id"], operation["operation_id"])
            self.assertEqual(item["baseline"], {"method":operation["method"],"path":operation["path"]})
            self.assertEqual(item["variation"]["test_value"], "placeholder")
            self.assertTrue(item["rule_id"].startswith("QWEN3-"))

    def test_single_operation_final_batch(self):
        bindings = gateway._operation_bindings(OPS[:1])
        self.assertEqual(gateway._response_schema(bindings)["required"], ["op_1"])
        self.assertEqual(len(gateway._validate_batch(drafts(1), bindings)), 1)

    def test_bindings_are_request_local_and_immutable(self):
        original = dict(OPS[0])
        bindings = gateway._operation_bindings([original])
        original["path"] = "/changed"
        self.assertEqual(bindings["op_1"]["path"], OPS[0]["path"])
        with self.assertRaises(TypeError):
            bindings["op_1"]["path"] = "/replacement"
        with self.assertRaises(TypeError):
            bindings["op_2"] = original

    def test_missing_and_extra_operation_slots(self):
        self.assert_contract_reject(drafts(1), "missing_operation_slot")
        self.assert_contract_reject(drafts(3), "unexpected_operation_slot")
        self.assert_contract_reject([], "wrong_batch_type")

    def test_model_cannot_supply_scope_fields(self):
        for field in ["operation_id","baseline","method","path","application_id"]:
            with self.subTest(field=field):
                value = drafts()
                value["op_1"][field] = "untrusted-fixture"
                self.assert_contract_reject(value, "unexpected_field")

    def test_invalid_enums_are_not_coerced(self):
        for field, value in [("category","protocol security"), ("priority","HIGH"),
                             ("category",False), ("priority",["low"])]:
            with self.subTest(field=field, value_type=type(value).__name__):
                data = drafts()
                data["op_1"][field] = value
                self.assert_contract_reject(data, "invalid_" + field)

    def test_missing_required_field(self):
        data = drafts()
        del data["op_1"]["verification"]
        self.assert_contract_reject(data, "missing_required_field")

    def test_wrong_empty_and_oversized_text(self):
        for value, reason in [(None,"title_wrong_type"), (False,"title_wrong_type"),
                              (123,"title_wrong_type"), ("  ","title_too_short"),
                              ("x"*121,"title_too_long")]:
            with self.subTest(reason=reason):
                data = drafts()
                data["op_1"]["title"] = value
                self.assert_contract_reject(data, reason)

    def test_invalid_prerequisites(self):
        for value, reason in [
            ("fixture","prerequisites_wrong_type"),
            ([], "prerequisites_wrong_count"),
            (["a","b","c"],"prerequisites_wrong_count"),
            ([False], "invalid_prerequisite"),
            ([" "], "invalid_prerequisite"),
            (["x"*121], "invalid_prerequisite"),
        ]:
            with self.subTest(reason=reason):
                data = drafts()
                data["op_1"]["prerequisites"] = value
                self.assert_contract_reject(data, reason)

    def test_duplicate_json_keys_rejected(self):
        for content in ['{"op_1":{},"op_1":{}}',
                        '{"op_1":{"title":"first","title":"second"}}']:
            with self.subTest(content_length=len(content)):
                with self.assertRaises(HTTPException) as cm:
                    gateway._extract_response(wire_response(content=content))
                self.assertIn("duplicate_json_key", cm.exception.detail)

    def test_truncated_valid_json_rejected_and_slot_released(self):
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = Response(wire_response(finish="length"))
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(self.bindings)
            self.assertIn("truncated", cm.exception.detail)
        self.assert_released_once()

    def test_other_finish_reasons_rejected(self):
        for finish in [None, "tool_calls", "content_filter"]:
            with self.subTest(finish=finish):
                with self.assertRaises(HTTPException):
                    gateway._extract_response(wire_response(finish=finish))

    def test_busy_preserves_other_request_lock(self):
        self.assertTrue(self.slot.acquire(blocking=False))
        with patch.object(gateway, "build_opener") as factory:
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(self.bindings)
            self.assertEqual(cm.exception.status_code, 429)
            self.assertEqual(cm.exception.headers["Retry-After"], "15")
            factory.assert_not_called()
        self.assertFalse(self.slot.acquire(blocking=False))
        self.slot.release()

    def test_open_and_wrapped_timeouts_are_504(self):
        for error in [socket.timeout("fixture"), URLError(socket.timeout("fixture"))]:
            with self.subTest(kind=type(error).__name__):
                with patch.object(gateway, "build_opener") as factory:
                    factory.return_value.open.side_effect = error
                    with self.assertRaises(HTTPException) as cm:
                        gateway._call_qwen(self.bindings)
                    self.assertEqual(cm.exception.status_code, 504)
                self.assert_released_once()

    def test_read_timeout_is_504(self):
        class SlowResponse(Response):
            def read(self, limit): raise socket.timeout("fixture read")
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = SlowResponse(wire_response())
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(self.bindings)
            self.assertEqual(cm.exception.status_code, 504)
        self.assert_released_once()

    def test_connection_error_is_503(self):
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.side_effect = URLError(ConnectionRefusedError("fixture"))
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(self.bindings)
            self.assertEqual(cm.exception.status_code, 503)
        self.assert_released_once()

    def test_http_error_is_502_without_unconstrained_retry(self):
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.side_effect = HTTPError(
                gateway.DEFAULT_ENDPOINT, 400, "fixture", {}, None)
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(self.bindings)
            self.assertEqual(cm.exception.status_code, 502)
            self.assertEqual(factory.return_value.open.call_count, 1)
        self.assert_released_once()

    def test_bad_wire_responses_release_slot(self):
        cases = [
            Response(wire_response(content="{unfinished")),
            Response(wire_response(content="[]")),
            Response(wire_response(content='{"op_1":NaN}')),
            Response(b"x" * (gateway.MAX_RESPONSE_BYTES + 1)),
            Response({"choices":[None]}),
        ]
        for response in cases:
            with self.subTest(size=len(response.content)):
                with patch.object(gateway, "build_opener") as factory:
                    factory.return_value.open.return_value = response
                    with self.assertRaises(HTTPException) as cm:
                        gateway._call_qwen(self.bindings)
                    self.assertEqual(cm.exception.status_code, 502)
                self.assert_released_once()

    def test_validation_logs_only_reasons_and_counts(self):
        data = drafts()
        data["op_1"]["category"] = "private-fixture-value"
        data["private-extra-key"] = {}
        with self.assertLogs(gateway.LOGGER, level="WARNING") as captured:
            with self.assertRaises(HTTPException) as cm:
                gateway._validate_batch(data, self.bindings, "fixture-request")
        logs = "\n".join(captured.output)
        for secret in ["private-fixture-value","private-extra-key",OPS[0]["path"],OPS[0]["operation_id"]]:
            self.assertNotIn(secret, logs)
            self.assertNotIn(secret, cm.exception.detail)
        self.assertIn("invalid_category", logs)
        self.assertIn("unexpected_operation_slot", logs)
        self.assertIn("fixture-request", logs)

if __name__ == "__main__":
    unittest.main(verbosity=2)
