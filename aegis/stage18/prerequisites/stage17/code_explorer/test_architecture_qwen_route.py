import hashlib
import json
import unittest
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import architecture_qwen as qwen

SNAPSHOT = '10000000-0000-4000-8000-000000000001'


class Repository:
    def __init__(self):
        self.allowed = True
        self.calls = []

    def authorize(self, org, subject, write=False):
        self.calls.append(('authorize', org, subject, write))
        if not self.allowed:
            raise HTTPException(403, 'Insufficient permissions')

    def detail(self, org, subject, identifier):
        self.calls.append(('detail', org, subject, str(identifier)))
        return {'snapshot': {'source': {'revision': 'fixture'}}, 'links': [], 'explanations': []}

    def save_explanation(self, org, subject, identifier, node_id, model, question, digest, response, input_json):
        assert hashlib.sha256(input_json.encode()).hexdigest() == digest
        assert json.loads(input_json)['question'] == question
        self.calls.append(('save', org, subject, str(identifier)))
        return {'explanation': {'id': 'saved', 'response': response, 'model': model,
                               'node_id': node_id, 'review_state': 'unreviewed'}}


class ExplanationRouteTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repository()
        self.app = FastAPI()
        qwen.install_explanations(self.app, self.repo, lambda: ('org-a', 'owner-a'))
        self.client = TestClient(self.app)
        self.url = '/api/code-explorer/snapshots/' + SNAPSHOT + '/explain'

    def test_explanation_uses_authenticated_identity_and_saves_traceable_draft(self):
        context = {'question': 'Explain.', 'selected_node_id': 'n'}
        prompt = json.dumps(context, ensure_ascii=False, separators=(',', ':'))
        response = {'summary': 'A supplied module.', 'observations': [], 'unknowns': []}
        value = {'context': context, 'node_id': 'n', 'model': qwen.MODEL,
                 'input_sha256': hashlib.sha256(prompt.encode()).hexdigest(), 'explanation': response}
        with patch.object(qwen, 'explain', return_value=value) as explain:
            result = self.client.post(self.url, headers={'X-Kalisec-Request': '1'},
                                      json={'node_id': 'n', 'question': '  Explain.  '})
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()['explanation']['review_state'], 'unreviewed')
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.assertIn(('save', 'org-a', 'owner-a', SNAPSHOT), self.repo.calls)
        self.assertEqual(explain.call_args.args[2], 'Explain.')

    def test_denied_role_never_reads_snapshot_or_calls_model(self):
        self.repo.allowed = False
        with patch.object(qwen, 'explain') as explain:
            result = self.client.post(self.url, headers={'X-Kalisec-Request': '1'},
                                      json={'node_id': 'n', 'question': 'Explain.'})
        self.assertEqual(result.status_code, 403)
        self.assertFalse(explain.called)
        self.assertFalse(any(call[0] == 'detail' for call in self.repo.calls))

    def test_missing_browser_request_header_prevents_model_use(self):
        with patch.object(qwen, 'explain') as explain:
            result = self.client.post(self.url, json={'node_id': 'n', 'question': 'Explain.'})
        self.assertEqual(result.status_code, 403)
        self.assertFalse(explain.called)

    def test_generation_error_does_not_persist_partial_output(self):
        with patch.object(qwen, 'explain', side_effect=HTTPException(502, 'EXPLAIN_RESPONSE_INCOMPLETE')):
            result = self.client.post(self.url, headers={'X-Kalisec-Request': '1'},
                                      json={'node_id': 'n', 'question': 'Explain.'})
        self.assertEqual(result.status_code, 502)
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.assertFalse(any(call[0] == 'save' for call in self.repo.calls))


if __name__ == '__main__':
    unittest.main()
