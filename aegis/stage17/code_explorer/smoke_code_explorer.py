"""Offline registration and graph-contract smoke test using production dependencies."""
import sys
import types
from fastapi import FastAPI

stub = types.ModuleType('app')
stub.tenant_context = lambda: ('fixture-org', 'fixture-owner')
stub.scoped_connection = lambda *args: None
stub.require_portal_role = lambda *args, **kwargs: None
stub.portal_audit = lambda *args, **kwargs: None
sys.modules['app'] = stub

from code_explorer import install_code_explorer, validate_snapshot
from architecture_qwen import install_explanations, build_context, validate_explanation

graph = {
    'schema_version': 'kalisec.architecture.v1', 'application': 'Fictional smoke example',
    'source': {'kind': 'local_snapshot', 'revision': 'sha256:' + 'a' * 64,
               'label': 'Synthetic fixture', 'captured_at': '2026-12-18T00:00:00Z'},
    'generator': {'name': 'synthetic-smoke', 'version': '1'},
    'coverage': {'languages': ['python'], 'files_analyzed': 1, 'files_total': 1,
                 'limitations': ['Synthetic fixture; no runtime evidence.'], 'excluded': []},
    'nodes': [{'id': 'example', 'label': 'Example', 'kind': 'file', 'path': 'example.py',
               'line': 1, 'end_line': 1, 'language': 'python', 'evidence': 'static'}],
    'edges': []}
assert validate_snapshot(graph) is graph
context, prompt, digest = build_context(graph, 'example', 'Explain the supplied structure.')
assert context['selected_node_id'] == 'example' and len(digest) == 64
validate_explanation({'summary': 'The supplied example contains one file.',
                      'observations': [{'text': 'One file is supplied.', 'node_ids': ['example']}],
                      'unknowns': ['No runtime behavior was supplied.']}, ['example'])
app = FastAPI()
repository = install_code_explorer(app)
install_explanations(app, repository, stub.tenant_context)
paths = {route.path for route in app.routes}
assert '/api/code-explorer/snapshots' in paths
assert '/api/code-explorer/snapshots/{snapshot_id}/links' in paths
assert '/api/code-explorer/snapshots/{snapshot_id}/export' in paths
assert '/api/code-explorer/snapshots/{snapshot_id}/explain' in paths
print('Code Explorer graph contract and route registration passed offline.')
