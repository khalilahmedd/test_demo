import io
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

import architecture_qwen as qwen


def sample():
    return {"source": {"revision": "sha256:" + "a" * 64},
            "generator": {"name": "fixture", "version": "1"},
            "coverage": {"limitations": ["Static fixture only"]},
            "nodes": [{"id": "controller", "label": "Controller", "kind": "module",
                       "path": "app/controller.py", "line": 1, "end_line": 4,
                       "language": "python", "evidence": "static", "excerpt": "import app.service"},
                      {"id": "service", "label": "Service", "kind": "module",
                       "path": "app/service.py", "line": 1, "end_line": 2,
                       "language": "python", "evidence": "static"}],
            "edges": [{"id": "edge1", "source": "controller", "target": "service",
                       "kind": "imports", "path": "app/controller.py", "line": 1,
                       "evidence": "static"}]}


def output(ref="controller", finish="stop"):
    return {"choices": [{"finish_reason": finish, "message": {"content": json.dumps({
        "summary": "The selected controller imports the service.",
        "observations": [{"text": "A static import is recorded.", "node_ids": [ref]}],
        "unknowns": ["Runtime behavior was not supplied."]})}}]}


class FakeOpener:
    def __init__(self, result=None, busy=False):
        self.result = result or output()
        self.busy = busy
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        if request.full_url.endswith("/slots"):
            value = [{"id": 0, "is_processing": self.busy}]
        else:
            value = self.result
        return io.BytesIO(json.dumps(value).encode())


class ExplanationTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict("os.environ", {"KALIL_QWEN_MODEL": qwen.MODEL})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.runtime = SimpleNamespace(_settings=lambda: qwen.MODEL_ENDPOINT,
                                       INFERENCE_SLOT=threading.BoundedSemaphore(1))

    def test_valid_result_contains_provenance_and_uses_current_private_model(self):
        opener = FakeOpener()
        result = qwen.explain(sample(), "controller", "Explain this component.",
                              runtime=self.runtime, opener=opener)
        self.assertEqual(result["review_state"], "unreviewed")
        self.assertEqual(result["source_revision"], sample()["source"]["revision"])
        self.assertEqual(len(result["input_sha256"]), 64)
        payload = json.loads(opener.requests[1].data)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(payload["model"], "Qwen3-32B")
        self.assertFalse(payload["stream"])
        self.assertTrue(all(req.full_url.startswith(qwen.MODEL_ENDPOINT + "/") for req in opener.requests))

    def test_busy_shared_planner_slot_prevents_all_network_calls(self):
        opener = FakeOpener()
        self.runtime.INFERENCE_SLOT.acquire()
        with self.assertRaises(HTTPException) as failure:
            qwen.explain(sample(), "controller", "Explain.", runtime=self.runtime, opener=opener)
        self.assertEqual(failure.exception.status_code, 429)
        self.assertEqual(opener.requests, [])
        self.runtime.INFERENCE_SLOT.release()

    def test_busy_inference_from_previous_timeout_does_not_submit_new_generation(self):
        opener = FakeOpener(busy=True)
        with self.assertRaises(HTTPException) as failure:
            qwen.explain(sample(), "controller", "Explain.", runtime=self.runtime, opener=opener)
        self.assertEqual(failure.exception.detail, "EXPLAIN_BUSY")
        self.assertEqual(len(opener.requests), 1)
        self.assertTrue(self.runtime.INFERENCE_SLOT.acquire(blocking=False))

    def test_unprovided_source_citation_rejected_and_slot_released(self):
        with self.assertRaises(HTTPException) as failure:
            qwen.explain(sample(), "controller", "Explain.", runtime=self.runtime,
                         opener=FakeOpener(output(ref="made-up-component")))
        self.assertEqual(failure.exception.detail, "EXPLAIN_RESPONSE_INVALID")
        self.assertTrue(self.runtime.INFERENCE_SLOT.acquire(blocking=False))

    def test_truncated_result_not_saved_as_complete(self):
        with self.assertRaises(HTTPException) as failure:
            qwen.explain(sample(), "controller", "Explain.", runtime=self.runtime,
                         opener=FakeOpener(output(finish="length")))
        self.assertEqual(failure.exception.detail, "EXPLAIN_RESPONSE_INCOMPLETE")

    def test_unknown_node_rejected_before_model_request(self):
        opener = FakeOpener()
        with self.assertRaises(HTTPException):
            qwen.explain(sample(), "missing", "Explain.", runtime=self.runtime, opener=opener)
        self.assertEqual(opener.requests, [])

    def test_unapproved_endpoint_never_receives_source(self):
        self.runtime._settings = lambda: "https://example.invalid"
        opener = FakeOpener()
        with self.assertRaises(HTTPException) as failure:
            qwen.explain(sample(), "controller", "Explain.", runtime=self.runtime, opener=opener)
        self.assertEqual(failure.exception.detail, "EXPLAIN_NOT_CONFIGURED")
        self.assertEqual(opener.requests, [])

    def test_prompt_is_bounded_and_does_not_include_whole_repository(self):
        graph = sample()
        for i in range(30):
            node = dict(graph["nodes"][1], id="module" + str(i), label="م" * 120)
            graph["nodes"].append(node)
            graph["edges"].append(dict(graph["edges"][0], id="e" + str(i), target=node["id"]))
        context, encoded, _digest = qwen.build_context(graph, "controller", "Explain.")
        self.assertLessEqual(len(context["nodes"]), 8)
        self.assertLessEqual(len(encoded), qwen.MAX_CONTEXT_BYTES)
        self.assertEqual(context["limits"]["adjacent_edges_total"], 31)
        self.assertLess(context["limits"]["edges_supplied"], 31)

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaises(ValueError):
            qwen.strict_json('{"summary":"first","summary":"second"}')

    def test_private_service_redirect_rejected(self):
        with self.assertRaises(HTTPException) as failure:
            qwen._NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.invalid")
        self.assertEqual(failure.exception.detail, "EXPLAIN_UPSTREAM_REDIRECT")


if __name__ == "__main__":
    unittest.main()
