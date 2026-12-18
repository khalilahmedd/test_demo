import copy
import hashlib
import io
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from fastapi import HTTPException
from assessment_context import evidence_qwen as qwen


def manifest():
    return {
        "schema_version": "kalisec.context.v1",
        "operation": {"id": "op:1", "method": "GET", "path": "/sample"},
        "declared_context": {"role_label": "Reader", "expected_behavior": "Read sample data"},
        "evidence": [{"id": "ev:1", "response_preview": '{"message":"Sample"}'}],
        "source_evidence": [], "missing_context": ["Source revision not supplied"],
        "limitations": ["Role supplied by assessor"],
        "coverage": {"evidence_records_selected": 1, "source_ranges_selected": 0,
                     "source_ranges_supplied": 0, "http_preview_truncations": 0},
        "references": [{"id": "op:1", "kind": "operation", "label": "Sample operation"},
                       {"id": "ev:1", "kind": "evidence", "label": "Imported record 1"}],
    }


def draft():
    return {"summary": "The imported sample contains a response.",
            "observations": [{"text": "A sample message is present.", "reference_ids": ["ev:1"]}],
            "missing_context": ["The runtime role is unverified."],
            "conclusion": "context_summary", "limitations": ["The source revision is unknown."]}


def result(value=None, finish="stop", **message_fields):
    message = {"content": json.dumps(draft() if value is None else value), **message_fields}
    return {"choices": [{"finish_reason": finish, "message": message}]}


class Response(io.BytesIO):
    def __init__(self, value):
        super().__init__(value if isinstance(value, bytes) else json.dumps(value).encode())


class Opener:
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        value = self.responses.pop(0)
        if isinstance(value, BaseException):
            raise value
        return Response(value)


class ModelReviewTests(unittest.TestCase):
    def setUp(self):
        self.slot = threading.Semaphore(1)
        self.runtime = SimpleNamespace(_settings=lambda: qwen.MODEL_ENDPOINT, INFERENCE_SLOT=self.slot)
        self.env = patch.dict("os.environ", {"KALIL_QWEN_MODEL": qwen.MODEL})
        self.env.start()
        self.addCleanup(self.env.stop)

    def call(self, value=None, **kwargs):
        opener = Opener([{"is_processing": False}], result() if value is None else value)
        answer = qwen.review(manifest(), runtime=self.runtime, opener=opener, **kwargs)
        return answer, opener

    def assert_released(self):
        self.assertTrue(self.slot.acquire(blocking=False))
        self.slot.release()

    def test_review_retains_exact_input_and_uses_only_fixed_private_service(self):
        source = manifest()
        source["evidence"][0]["response_preview"] = "https://example.invalid/never-contact"
        original = copy.deepcopy(source)
        opener = Opener([{"is_processing": False}], result())
        answer = qwen.review(source, runtime=self.runtime, opener=opener)
        self.assertEqual(source, original)
        self.assertEqual([r.full_url for r, _ in opener.requests],
                         [qwen.MODEL_ENDPOINT + "/slots", qwen.MODEL_ENDPOINT + "/v1/chat/completions"])
        self.assertEqual(answer["review_state"], "unreviewed")
        self.assertEqual(hashlib.sha256(answer["input_json"].encode()).hexdigest(), answer["input_sha256"])
        payload = json.loads(opener.requests[1][0].data)
        self.assertEqual(payload["messages"][1]["content"], answer["input_json"])
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(payload["max_tokens"], 700)
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assert_released()

    def test_occupied_shared_slot_never_opens_network_or_releases_other_work(self):
        self.slot.acquire()
        opener = Opener()
        with self.assertRaises(HTTPException) as caught:
            qwen.review(manifest(), runtime=self.runtime, opener=opener)
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (429, "EVIDENCE_MODEL_BUSY"))
        self.assertEqual(opener.requests, [])
        self.assertFalse(self.slot.acquire(blocking=False))
        self.slot.release()

    def test_busy_model_does_not_submit_generation(self):
        opener = Opener([{"is_processing": True}])
        with self.assertRaises(HTTPException) as caught:
            qwen.review(manifest(), runtime=self.runtime, opener=opener)
        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(len(opener.requests), 1)
        self.assert_released()

    def test_unknown_slots_fail_without_generation(self):
        for slots in ({"status": "ok"}, [], [{"is_processing": "false"}], [{}]):
            with self.subTest(slots=slots):
                opener = Opener(slots)
                with self.assertRaises(HTTPException) as caught:
                    qwen.review(manifest(), runtime=self.runtime, opener=opener)
                self.assertEqual(caught.exception.detail, "EVIDENCE_MODEL_STATUS_UNAVAILABLE")
                self.assertEqual(len(opener.requests), 1)
                self.assert_released()

    def test_incomplete_generation_or_tool_call_never_returns_draft(self):
        for value in (result(finish="length"), result(tool_calls=[{"name": "ignored"}]),
                      {"choices": []}, {"choices": [{"finish_reason": "stop", "message": {"content": None}}]}):
            with self.subTest(value=value):
                with self.assertRaises(HTTPException):
                    self.call(value)
                self.assert_released()

    def test_invalid_or_unsupported_citation_rejected(self):
        for references in (["not-supplied"], [], ["ev:1", "ev:1"], [{}]):
            value = draft()
            value["observations"][0]["reference_ids"] = references
            with self.subTest(references=references), self.assertRaises(HTTPException):
                self.call(result(value))
            self.assert_released()

    def test_confirmed_finding_verdict_outside_schema_rejected(self):
        value = draft()
        value["conclusion"] = "confirmed_finding"
        with self.assertRaises(HTTPException):
            self.call(result(value))

    def test_duplicate_json_keys_rejected(self):
        value = result()
        value["choices"][0]["message"]["content"] = '{"summary":"a","summary":"b"}'
        with self.assertRaises(HTTPException) as caught:
            self.call(value)
        self.assertEqual(caught.exception.detail, "EVIDENCE_MODEL_RESPONSE_INVALID")

    def test_upstream_429_is_terminal_and_not_worker_busy_retry(self):
        opener = Opener([{"is_processing": False}], HTTPError(qwen.MODEL_ENDPOINT, 429, "busy", {}, None))
        with self.assertRaises(HTTPException) as caught:
            qwen.review(manifest(), runtime=self.runtime, opener=opener)
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (502, "EVIDENCE_MODEL_UPSTREAM_ERROR"))
        self.assert_released()

    def test_timeout_releases_slot_and_is_terminal(self):
        opener = Opener([{"is_processing": False}], TimeoutError("private content must not leak"))
        with self.assertRaises(HTTPException) as caught:
            qwen.review(manifest(), runtime=self.runtime, opener=opener)
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (504, "EVIDENCE_MODEL_TIMEOUT"))
        self.assertNotIn("private", str(caught.exception.detail))
        self.assert_released()

    def test_oversized_output_is_bounded(self):
        opener = Opener([{"is_processing": False}], b" " * (qwen.MAX_RESPONSE_BYTES + 100))
        with self.assertRaises(HTTPException) as caught:
            qwen.review(manifest(), runtime=self.runtime, opener=opener)
        self.assertEqual(caught.exception.detail, "EVIDENCE_MODEL_RESPONSE_LIMIT")
        self.assert_released()

    def test_other_endpoint_or_model_cannot_be_selected(self):
        self.runtime._settings = lambda: "https://example.invalid"
        with self.assertRaises(HTTPException) as caught:
            qwen.review(manifest(), runtime=self.runtime, opener=Opener())
        self.assertEqual(caught.exception.detail, "EVIDENCE_MODEL_NOT_CONFIGURED")
        self.assert_released()

    def test_input_is_deterministic_and_never_silently_truncated(self):
        first = manifest()
        second = dict(reversed(list(first.items())))
        self.assertEqual(qwen.prepare_input(first)[1:3], qwen.prepare_input(second)[1:3])
        first["limitations"] = ["x" * 13000]
        with self.assertRaises(HTTPException) as caught:
            qwen.prepare_input(first)
        self.assertEqual(caught.exception.status_code, 413)

    def test_malformed_references_cannot_crash_validation(self):
        for malformed in ({"id": "a", "kind": {}, "label": "bad"},
                          {"id": {}, "kind": "evidence", "label": "bad"}):
            source = manifest()
            source["references"] = [malformed]
            with self.assertRaises(HTTPException):
                qwen.prepare_input(source)

    def test_redirects_are_refused(self):
        with self.assertRaises(HTTPException) as caught:
            qwen._NoRedirect().redirect_request(None, None, 302, "move", {}, "https://example.invalid")
        self.assertEqual(caught.exception.detail, "EVIDENCE_MODEL_REDIRECT")

    def test_expired_deadline_never_reads_more_data(self):
        opener = Opener({"ok": True})
        with patch.object(qwen.time, "monotonic", return_value=10), self.assertRaises(HTTPException) as caught:
            qwen._read_response(opener, None, 480, 1000, 9)
        self.assertEqual(caught.exception.detail, "EVIDENCE_MODEL_TIMEOUT")
        self.assertEqual(opener.requests, [])


if __name__ == "__main__":
    unittest.main()
