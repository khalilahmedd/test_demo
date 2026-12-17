"""Offline behavioral tests for the CPU inference gateway; no model or database calls."""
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
    {"operation_id": "op-one", "application_id": "app", "method": "GET",
     "path": "/status/one", "name": "Status one", "surface": "rest"},
    {"operation_id": "op-two", "application_id": "app", "method": "GET",
     "path": "/status/two", "name": "Status two", "surface": "rest"},
]

def candidate(op):
    return {"operation_id": op["operation_id"], "title": "Review documented response schema",
            "category": "Protocol security", "priority": "low",
            "baseline": {"method": op["method"], "path": op["path"]},
            "variation": {"description": "Review a local fixture", "test_value": "fixture"},
            "expected_secure_behavior": "Match the documented response schema.",
            "verification": "Compare the fixture with the documented contract.",
            "prerequisites": ["Local fixture only"]}

def wire_response(finish="stop", content=None):
    if content is None:
        content = json.dumps({"scenarios": [candidate(op) for op in OPS]})
    return {"choices": [{"finish_reason": finish, "message": {"content": content}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 300, "total_tokens": 420}}

class Response:
    def __init__(self, value):
        self.content = value if isinstance(value, bytes) else json.dumps(value).encode()
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, limit): return self.content[:limit]

class GatewayTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(gateway.os.environ, {
            "KALIL_QWEN_ENABLED": "true",
            "KALIL_QWEN_URL": gateway.DEFAULT_ENDPOINT,
            "KALIL_QWEN_MODEL": gateway.MODEL_ALIAS})
        env.start()
        self.addCleanup(env.stop)
        self.slot = threading.BoundedSemaphore(1)
        slot_patch = patch.object(gateway, "INFERENCE_SLOT", self.slot)
        slot_patch.start()
        self.addCleanup(slot_patch.stop)

    def assert_released_once(self):
        self.assertTrue(self.slot.acquire(blocking=False))
        self.assertFalse(self.slot.acquire(blocking=False))
        self.slot.release()

    def test_success_uses_small_budget_and_releases_slot(self):
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = Response(wire_response())
            result = gateway._call_qwen(OPS)
            args, kwargs = factory.return_value.open.call_args
            body = json.loads(args[0].data)
            self.assertEqual(kwargs["timeout"], 480)
            self.assertEqual(body["max_tokens"], 1200)
            self.assertFalse(body["chat_template_kwargs"]["enable_thinking"])
            self.assertEqual(len(result), 2)
        self.assert_released_once()

    def test_busy_does_not_release_another_request_slot(self):
        self.assertTrue(self.slot.acquire(blocking=False))
        with patch.object(gateway, "build_opener") as factory:
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(OPS)
            self.assertEqual(cm.exception.status_code, 429)
            self.assertEqual(cm.exception.headers["Retry-After"], "15")
            factory.assert_not_called()
        self.assertFalse(self.slot.acquire(blocking=False))
        self.slot.release()

    def test_direct_and_wrapped_timeouts_are_504_and_release(self):
        for error in [socket.timeout("fixture"), URLError(socket.timeout("fixture"))]:
            with self.subTest(kind=type(error).__name__):
                with patch.object(gateway, "build_opener") as factory:
                    factory.return_value.open.side_effect = error
                    with self.assertRaises(HTTPException) as cm:
                        gateway._call_qwen(OPS)
                    self.assertEqual(cm.exception.status_code, 504)
                self.assert_released_once()

    def test_read_timeout_is_504_and_releases(self):
        class SlowResponse(Response):
            def read(self, limit):
                raise socket.timeout("fixture read timeout")
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = SlowResponse(wire_response())
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(OPS)
            self.assertEqual(cm.exception.status_code, 504)
        self.assert_released_once()

    def test_one_operation_final_batch_is_valid(self):
        mapping = {OPS[0]["operation_id"]: OPS[0]}
        self.assertEqual(len(gateway._validate_batch([candidate(OPS[0])], mapping)), 1)

    def test_connection_failure_is_503_and_releases(self):
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.side_effect = URLError(ConnectionRefusedError("fixture"))
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(OPS)
            self.assertEqual(cm.exception.status_code, 503)
        self.assert_released_once()

    def test_upstream_http_failure_is_502_and_releases(self):
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.side_effect = HTTPError(
                gateway.DEFAULT_ENDPOINT, 500, "fixture", {}, None)
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(OPS)
            self.assertEqual(cm.exception.status_code, 502)
        self.assert_released_once()

    def test_truncated_valid_json_is_rejected_and_releases(self):
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = Response(wire_response(finish="length"))
            with self.assertRaises(HTTPException) as cm:
                gateway._call_qwen(OPS)
            self.assertEqual(cm.exception.status_code, 502)
            self.assertIn("truncated", cm.exception.detail)
        self.assert_released_once()

    def test_malformed_content_and_oversized_response_release(self):
        cases = [
            Response(wire_response(content="{unfinished")),
            Response(b"x" * (gateway.MAX_RESPONSE_BYTES + 1)),
            Response({"choices": [None]}),
        ]
        for response in cases:
            with self.subTest(response_size=len(response.content)):
                with patch.object(gateway, "build_opener") as factory:
                    factory.return_value.open.return_value = response
                    with self.assertRaises(HTTPException) as cm:
                        gateway._call_qwen(OPS)
                    self.assertEqual(cm.exception.status_code, 502)
                self.assert_released_once()

    def test_complete_batch_and_missing_duplicate_out_of_scope_results(self):
        mapping = {op["operation_id"]: op for op in OPS}
        good = [candidate(op) for op in OPS]
        self.assertEqual(len(gateway._validate_batch(good, mapping)), 2)
        for invalid in [good[:1], [good[0], good[0]],
                        [dict(good[0], operation_id="outside"), good[1]], good + good]:
            with self.subTest(count=len(invalid)):
                with self.assertRaises(HTTPException) as cm:
                    gateway._validate_batch(invalid, mapping)
                self.assertEqual(cm.exception.status_code, 502)

    def test_logs_exclude_model_content(self):
        response = wire_response(content=json.dumps({"scenarios": [{"note": "private-fixture-value"}]}))
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = Response(response)
            with self.assertLogs(gateway.LOGGER, level="INFO") as captured:
                gateway._call_qwen(OPS)
        logs = "\n".join(captured.output)
        self.assertNotIn("private-fixture-value", logs)
        self.assertIn("qwen_request_start", logs)
        self.assertIn("qwen_request_end", logs)
        self.assert_released_once()

if __name__ == "__main__":
    unittest.main(verbosity=2)
