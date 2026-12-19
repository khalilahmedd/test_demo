"""Offline verifier checks; no Kubernetes or inference server is contacted."""
import base64
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import subprocess
import unittest
from unittest.mock import patch
import urllib.error
import zlib


spec = importlib.util.spec_from_file_location(
    "verify_models", Path(__file__).resolve().parents[1] / "verify_models.py")
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


def embedding_result():
    vector = [0.0] * 1024
    vector[0] = 1.0
    return {"data": [{"index": i, "embedding": list(vector)} for i in range(2)]}


def chat_result(content):
    return {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}


class FakeClient:
    def __init__(self, busy=False, fail=None):
        self.calls = []
        self.auth_calls = []
        self.busy = busy
        self.fail = fail

    def request(self, name, path, payload=None, health=False, auth="valid"):
        self.calls.append((name, path, payload))
        if auth != "valid":
            self.auth_calls.append((name, path, auth, payload))
            raise verify.VerificationError("HTTP_401")
        if self.fail == (name, path):
            raise verify.VerificationError("HTTP_503")
        if path == "/health":
            return {"status": "ok"}
        if path == "/slots":
            return [{"is_processing": self.busy}]
        if path == "/v1/models":
            return {"data": [{"id": verify.MODELS[name][1]}]}
        if path == "/v1/embeddings":
            return embedding_result()
        if path == "/v1/rerank":
            return {"results": [{"index": 0, "relevance_score": 0.8},
                                {"index": 1, "relevance_score": 0.1}]}
        if name == "coder":
            return chat_result("The function returns 3.")
        if name == "vision":
            return chat_result("Red.")
        raise AssertionError("unexpected call")


class VerificationTests(unittest.TestCase):
    def test_all_models_receive_one_inference_in_selected_order(self):
        client = FakeClient()
        events = []
        ticks = iter(range(8))
        self.assertEqual(verify.run_checks(client, list(verify.MODEL_ORDER), events.append,
                                          lambda: next(ticks)), 0)
        inferences = [entry for entry in client.calls if entry[2] is not None]
        self.assertEqual([entry[0] for entry in inferences], list(verify.MODEL_ORDER))
        self.assertEqual(len(inferences), 4)
        self.assertEqual(client.auth_calls, [
            (name, "/v1/models", auth, None)
            for name in verify.MODEL_ORDER for auth in ("missing", "invalid")])
        self.assertFalse(events[0]["global_lock"])
        self.assertFalse(events[-1]["application_integration_verified"])
        self.assertFalse(events[-1]["task_quality_evaluated"])
        self.assertTrue(all(event["elapsed_s"] == 1 for event in events
                            if event["event"] == "model_pass"))
        self.assertTrue(all(event["authentication"] == {
            "missing_key": "rejected", "incorrect_key": "rejected"}
            for event in events if event["event"] == "model_pass"))

    def test_missing_or_wrong_key_acceptance_stops_before_inference(self):
        for accepted_auth in ("missing", "invalid"):
            client = FakeClient()
            original = client.request
            def request(name, path, payload=None, health=False, auth="valid"):
                if auth == accepted_auth:
                    return {"data": [{"id": verify.MODELS[name][1]}]}
                return original(name, path, payload, health, auth)
            client.request = request
            with self.subTest(auth=accepted_auth), self.assertRaisesRegex(
                    verify.VerificationError, "AUTHENTICATION_NOT_ENFORCED"):
                verify.run_checks(client, ["coder"], lambda _: None)
            self.assertFalse(any(entry[2] is not None for entry in client.calls))

    def test_auth_requires_401_or_403_and_does_not_retry(self):
        for code in ("HTTP_401", "HTTP_403", "HTTP_429", "HTTP_503",
                     "NETWORK_OR_TIMEOUT_FAILED"):
            client = FakeClient()
            with patch.object(client, "request", side_effect=verify.VerificationError(code)) as req:
                if code in ("HTTP_401", "HTTP_403"):
                    self.assertEqual(verify.check_authentication(client, "coder"), {
                        "missing_key": "rejected", "incorrect_key": "rejected"})
                    self.assertEqual(req.call_count, 2)
                else:
                    with self.assertRaisesRegex(verify.VerificationError,
                                                "AUTHENTICATION_REJECTION_UNVERIFIED"):
                        verify.check_authentication(client, "coder")
                    self.assertEqual(req.call_count, 1)

    def test_negative_auth_requests_use_no_key_or_different_key(self):
        key, requests = "a" * 43, []
        class Opener:
            def open(self, request, timeout):
                requests.append(request)
                raise urllib.error.HTTPError(request.full_url, 401, "private body", {}, None)
        client = verify.Client("kalisec-ai", key, opener=Opener())
        self.assertEqual(verify.check_authentication(client, "coder"), {
            "missing_key": "rejected", "incorrect_key": "rejected"})
        self.assertIsNone(requests[0].get_header("Authorization"))
        self.assertEqual(requests[1].get_header("Authorization"), "Bearer " + "b" + key[1:])
        self.assertTrue(all(request.get_method() == "GET" and request.data is None
                            and request.full_url.endswith("/v1/models") for request in requests))
        with self.assertRaisesRegex(verify.VerificationError, "INVALID_AUTH_CHECK"):
            client.request("coder", "/v1/chat/completions", {"model": "any"}, auth="invalid")
        self.assertEqual(len(requests), 2)

    def test_busy_baseline_prevents_all_smoke_requests(self):
        client = FakeClient(busy=True)
        with self.assertRaisesRegex(verify.VerificationError, "BASELINE_BUSY"):
            verify.run_checks(client, ["coder"], lambda _: None)
        self.assertFalse(any(entry[2] is not None for entry in client.calls))

    def test_unavailable_slots_do_not_assume_idle(self):
        client = FakeClient(fail=("baseline", "/slots"))
        with self.assertRaisesRegex(verify.VerificationError, "BASELINE_IDLE_UNVERIFIED"):
            verify.run_checks(client, ["vision"], lambda _: None)
        self.assertFalse(any(entry[2] is not None for entry in client.calls))

    def test_failure_does_not_repeat_inference(self):
        client = FakeClient(fail=("coder", "/v1/chat/completions"))
        with self.assertRaisesRegex(verify.VerificationError, "HTTP_503"):
            verify.run_checks(client, ["coder", "vision"], lambda _: None)
        self.assertEqual([entry[0] for entry in client.calls if entry[2] is not None],
                         ["coder"])

    def test_embedding_rejects_wrong_dimensions_nan_norm_and_indices(self):
        modifications = [
            lambda r: r["data"][0]["embedding"].pop(),
            lambda r: r["data"][0]["embedding"].__setitem__(0, float("nan")),
            lambda r: r["data"][0]["embedding"].__setitem__(0, 0.1),
            lambda r: r["data"][1].__setitem__("index", 0),
            lambda r: r["data"][0]["embedding"].__setitem__(0, True),
            lambda r: r["data"][0]["embedding"].__setitem__(0, 10 ** 400),
            lambda r: r["data"][0]["embedding"].__setitem__(0, 1e308),
        ]
        for modify in modifications:
            with self.subTest(modify=modify):
                value = embedding_result()
                modify(value)
                with self.assertRaises(verify.VerificationError):
                    verify.validate_embeddings(value)

    def test_embedding_prefix_is_applied_to_query_only(self):
        client = FakeClient()
        verify.smoke(client, "embedding")
        payload = client.calls[0][2]
        self.assertTrue(payload["input"][0].startswith(verify.QUERY_PREFIX))
        self.assertFalse(payload["input"][1].startswith("Instruct:"))
        self.assertEqual(payload["model"], "Qwen3-Embedding-0.6B")

    def test_rerank_rejects_wrong_order_invalid_probability_and_indices(self):
        invalid = [
            {"results": [{"index": 1, "relevance_score": 0.8},
                         {"index": 0, "relevance_score": 0.1}]},
            {"results": [{"index": 0, "relevance_score": 0.4},
                         {"index": 1, "relevance_score": 0.4}]},
            {"results": [{"index": 0, "relevance_score": float("inf")},
                         {"index": 1, "relevance_score": 0.1}]},
            {"results": [{"index": 0, "relevance_score": 1.5},
                         {"index": 1, "relevance_score": 0.1}]},
            {"results": [{"index": 0, "relevance_score": 0.8},
                         {"index": 0, "relevance_score": 0.1}]},
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(verify.VerificationError):
                verify.validate_reranking(value)

    def test_rerank_preserves_document_indices_and_fictional_text(self):
        client = FakeClient()
        verify.smoke(client, "reranker")
        name, path, payload = client.calls[0]
        self.assertEqual(path, "/v1/rerank")
        self.assertEqual(payload["top_n"], 2)
        self.assertIn("Password reset", payload["documents"][0])
        self.assertEqual(payload["model"], "Qwen3-Reranker-0.6B")

    def test_chat_requires_completed_nonempty_content(self):
        for value in (chat_result(""), {"choices": [{"finish_reason": "length",
                            "message": {"content": "3"}}]}, {"choices": []}):
            with self.subTest(value=value), self.assertRaises(verify.VerificationError):
                verify.chat_content(value)

    def test_wrong_chat_answers_fail_semantic_fixture_check(self):
        for name, answer in (("coder", "It returns 4."), ("vision", "Blue.")):
            client = FakeClient()
            with patch.object(client, "request", return_value=chat_result(answer)):
                with self.assertRaises(verify.VerificationError):
                    verify.smoke(client, name)

    def test_synthetic_png_is_local_and_has_expected_pixels(self):
        uri = verify.synthetic_image()
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        png = base64.b64decode(uri.split(",", 1)[1], validate=True)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        offset, chunks = 8, {}
        while offset < len(png):
            size = struct.unpack(">I", png[offset:offset+4])[0]
            kind = png[offset+4:offset+8]
            data = png[offset+8:offset+8+size]
            crc = struct.unpack(">I", png[offset+8+size:offset+12+size])[0]
            self.assertEqual(crc, zlib.crc32(kind + data) & 0xffffffff)
            chunks[kind] = data
            offset += 12 + size
        self.assertEqual(struct.unpack(">II", chunks[b"IHDR"][:8]), (64, 64))
        expected = b"".join(b"\x00" + b"\xff\x00\x00" * 64 for _ in range(64))
        self.assertEqual(zlib.decompress(chunks[b"IDAT"]), expected)

    def test_json_rejects_duplicates_nonfinite_and_oversize(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}',
                    b"x" * (verify.MAX_RESPONSE_BYTES + 1)):
            with self.subTest(size=len(raw)), self.assertRaises(verify.VerificationError):
                verify.decode_json(raw)

    def test_api_key_read_is_one_exact_secret_and_not_reported(self):
        key = "a" * 43
        calls = []
        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, base64.b64encode(key.encode()), b"")
        self.assertEqual(verify.read_api_key("kalisec-ai", "suite-api", runner), key)
        command = calls[0][0]
        self.assertEqual(command[-5:], ["get", "secret", "suite-api", "-o",
                                       "jsonpath={.data.api-key}"])
        self.assertNotIn(key, " ".join(command))
        self.assertNotIn("env", calls[0][1])

    def test_host_passes_api_key_only_in_stdin(self):
        key, calls = "a" * 43, []
        def runner(command, **kwargs):
            calls.append((command, kwargs))
            if "get" in command:
                return subprocess.CompletedProcess(command, 0, base64.b64encode(key.encode()), b"")
            self.assertIn(key.encode(), kwargs["input"])
            self.assertNotIn(key, " ".join(command))
            self.assertNotIn("env", kwargs)
            return subprocess.CompletedProcess(command, 0, b"", b"")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = verify.main(["--model", "vision"], runner)
        self.assertEqual(result, 0)
        self.assertEqual(len(calls), 2)
        self.assertIn("kalisec-models-cpu-auth", calls[0][0])
        self.assertNotIn(key, output.getvalue())
        self.assertEqual(calls[1][0][-4:], ["--", "python", "-u", "-"])

    def test_host_rejects_duplicate_or_invalid_selection_before_secret_read(self):
        def runner(*_args, **_kwargs):
            self.fail("must not call kubectl")
        for args in (["--model", "coder", "--model", "coder"],
                     ["--namespace", "bad.example/path"], ["--timeout", "601"]):
            with self.subTest(args=args), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(verify.main(args, runner), 1)

    def test_wrong_model_list_does_not_send_inference(self):
        client = FakeClient()
        original = client.request
        def request(name, path, payload=None, health=False):
            if path == "/v1/models":
                return {"data": [{"id": "wrong-model"}]}
            return original(name, path, payload, health)
        client.request = request
        with self.assertRaisesRegex(verify.VerificationError, "EXPECTED_MODEL_NOT_LOADED"):
            verify.run_checks(client, ["coder"], lambda _: None)
        self.assertFalse(any(entry[2] is not None for entry in client.calls))

    def test_baseline_never_receives_new_service_bearer_key(self):
        key, requests = "a" * 43, []
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self, _limit): return b'{"status":"ok"}'
        class Opener:
            def open(self, request, timeout):
                requests.append(request)
                return Response()
        client = verify.Client("kalisec-ai", key, opener=Opener())
        client.request("baseline", "/health", health=True)
        client.request("coder", "/health", health=True)
        self.assertIsNone(requests[0].get_header("Authorization"))
        self.assertEqual(requests[1].get_header("Authorization"), "Bearer " + key)
        self.assertTrue(requests[1].full_url.startswith(
            "http://qwen3-coder.kalisec-ai.svc.cluster.local:8080/"))


if __name__ == "__main__":
    unittest.main()
