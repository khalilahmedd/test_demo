import copy
import hashlib
import json
import sys
import types
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import code_explorer as ce


ORG = '10000000-0000-4000-8000-000000000001'
APP = '20000000-0000-4000-8000-000000000001'
ASSESSMENT = '30000000-0000-4000-8000-000000000001'
SNAPSHOT = '40000000-0000-4000-8000-000000000001'


def fixture():
    return {
        'schema_version': ce.SCHEMA_VERSION, 'application': 'Sample',
        'source': {'kind': 'local_snapshot', 'revision': 'sha256:' + 'a' * 64,
                   'label': 'Local sample', 'captured_at': '2026-12-18T12:00:00Z'},
        'generator': {'name': 'sample-local', 'version': '1'},
        'coverage': {'languages': ['python'], 'files_analyzed': 2,
                     'files_total': 2, 'limitations': ['Static imports only'], 'excluded': []},
        'nodes': [
            {'id': 'a', 'label': 'A', 'kind': 'file', 'path': 'src/a.py', 'line': 1,
             'end_line': 20, 'language': 'python', 'evidence': 'static'},
            {'id': 'b', 'label': 'B', 'kind': 'file', 'path': 'src/b.py', 'line': 1,
             'end_line': 15, 'language': 'python', 'evidence': 'inferred'},
        ],
        'edges': [{'id': 'e1', 'source': 'a', 'target': 'b', 'kind': 'imports',
                   'path': 'src/a.py', 'line': 3, 'evidence': 'static'}],
    }


def record_row(graph=None):
    graph = graph or fixture()
    return (SNAPSHOT, APP, ASSESSMENT, 'Sample', graph['source']['revision'],
            graph['source']['label'], graph['generator']['name'], graph['generator']['version'],
            len(graph['nodes']), len(graph['edges']), hashlib.sha256(ce.canonical_bytes(graph)).hexdigest(),
            datetime(2026, 12, 18, tzinfo=timezone.utc))


class ValidationTests(unittest.TestCase):
    def rejected(self, fn, code='CODE_GRAPH_INVALID'):
        with self.assertRaises(HTTPException) as caught:
            fn()
        self.assertEqual(caught.exception.detail, code)

    def test_valid_graph_is_retained_without_promoting_imported_claims(self):
        graph = fixture()
        graph['nodes'][0]['evidence'] = 'reviewed'
        self.assertIs(ce.validate_snapshot(graph), graph)
        self.assertEqual(ce._record(record_row(graph))['provenance'], 'imported')

    def test_graph_paths_cannot_escape_or_be_urls(self):
        for path in ('/etc/passwd', '../src/a.py', 'src/../a.py', 'a\\b.py',
                     'https://example.test/a', 'C:/source/a.py', 'src//a.py', './a.py'):
            with self.subTest(path=path):
                graph = fixture()
                graph['nodes'][0]['path'] = path
                self.rejected(lambda: ce.validate_snapshot(graph))

    def test_duplicate_identifiers_dangling_edges_and_unknown_fields(self):
        graph = fixture()
        graph['nodes'][1]['id'] = 'a'
        self.rejected(lambda: ce.validate_snapshot(graph))
        graph = fixture()
        graph['edges'][0]['target'] = 'absent'
        self.rejected(lambda: ce.validate_snapshot(graph))
        graph = fixture()
        graph['command'] = 'do not execute'
        self.rejected(lambda: ce.validate_snapshot(graph))

    def test_nullable_coverage_and_module_locations_remain_unknown(self):
        graph = fixture()
        graph['coverage']['files_analyzed'] = None
        graph['coverage']['files_total'] = None
        graph['nodes'][0].update(kind='module', path='src', line=None, end_line=None)
        ce.validate_snapshot(graph)
        graph['nodes'][0]['end_line'] = 10
        self.rejected(lambda: ce.validate_snapshot(graph))

    def test_bool_is_not_count_and_timestamp_requires_timezone(self):
        graph = fixture()
        graph['coverage']['files_total'] = True
        self.rejected(lambda: ce.validate_snapshot(graph))
        graph = fixture()
        graph['source']['captured_at'] = '2026-12-18T12:00:00'
        self.rejected(lambda: ce.validate_snapshot(graph))

    def test_json_duplicate_keys_and_nonfinite_numbers_rejected(self):
        for raw in ('{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}', '{'):
            self.rejected(lambda: ce.strict_json(raw))

    def test_import_bytes_must_be_utf8(self):
        self.rejected(lambda: ce.strict_json('{"a":1}'.encode('utf-16')))

    def test_metadata_unicode_rejects_surrogates_and_control_codes(self):
        for value in ('bad\x00label', '\ud800'):
            graph = fixture()
            graph['application'] = value
            self.rejected(lambda: ce.validate_snapshot(graph))

    def test_links_are_explicit_review_records(self):
        link = {'node_id':'a', 'type':'requirement', 'title':'Reviewed rule',
                'description':'Keep independent approval.', 'reference':'POLICY-001',
                'status':'reviewed'}
        ce.validate_link(link, {'a'})
        link['node_id'] = 'b'
        self.rejected(lambda: ce.validate_link(link, {'a'}), 'CODE_LINK_INVALID')

    def test_model_citations_cannot_reference_absent_or_unsupplied_nodes(self):
        response = {'summary':'Draft', 'observations':[{'text':'A statement', 'node_ids':['b']}], 'unknowns':[]}
        self.rejected(lambda: ce.validate_explanation(response, {'a'}), 'CODE_EXPLANATION_INVALID')

    def test_export_preserves_link_status_and_neutralizes_active_markdown(self):
        graph = fixture()
        graph['nodes'][0]['label'] = '<img src="https://example.test/p"> [x](https://example.test)'
        detail = {'record':ce._record(record_row(graph)), 'snapshot':graph, 'links':[
            {'id':'link1', 'node_id':'a', 'type':'evidence', 'title':'Sample',
             'description':'![pixel](https://example.test/p)', 'reference':'https://example.test',
             'status':'unreviewed', 'author':'alice', 'created_at':'2026-12-18T12:00:00Z'}],
            'explanations':[]}
        result = ce.render_export(detail)
        self.assertIn('Review status: unreviewed', result)
        self.assertNotIn('<img', result)
        self.assertNotIn('![pixel]', result)
        self.assertIn('does not assert that tests were executed', result)
        self.assertIn('sha256', result)


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.cur = MagicMock()
        self.conn = MagicMock()
        self.conn.cursor.return_value.__enter__.return_value = self.cur
        self.role = MagicMock()
        self.audit = MagicMock()
        @contextmanager
        def scoped(org):
            self.assertEqual(org, ORG)
            yield self.conn
        self.repo = ce.ExplorerRepository(scoped, self.role, self.audit)

    def prepare_detail(self):
        self.cur.fetchone.return_value = record_row() + (fixture(),)
        self.cur.fetchall.side_effect = [[], []]

    def test_owner_context_and_explicit_scope_on_detail_queries(self):
        self.prepare_detail()
        detail = self.repo.detail(ORG, 'alice', SNAPSHOT)
        self.assertEqual(detail['record']['id'], SNAPSHOT)
        self.role.assert_called_once_with(self.conn, ORG, 'alice', write=False)
        for args in self.cur.execute.call_args_list:
            sql, params = args.args
            if 'FROM architecture.' in sql:
                self.assertIn('organization_id=%s AND owner_subject=%s', sql)
                self.assertEqual(params[:2], (ORG, 'alice'))

    def test_missing_or_other_owner_snapshot_has_same_not_found_error(self):
        self.cur.fetchone.return_value = None
        with self.assertRaises(HTTPException) as caught:
            self.repo.detail(ORG, 'bob', SNAPSHOT)
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (404,'CODE_SNAPSHOT_NOT_FOUND'))

    def test_db_exception_values_are_not_exposed(self):
        self.cur.execute.side_effect = RuntimeError('private-source-or-secret')
        with self.assertRaises(HTTPException) as caught:
            self.repo.list_snapshots(ORG,'alice')
        self.assertEqual(caught.exception.detail, 'CODE_STORAGE_UNAVAILABLE')

    def test_append_uses_advisory_lock_without_update_grants(self):
        self.prepare_detail()
        self.repo._detail(self.cur, ORG, 'alice', SNAPSHOT, lock=True)
        queries = [item.args[0] for item in self.cur.execute.call_args_list]
        self.assertTrue(any('pg_advisory_xact_lock' in sql for sql in queries))
        self.assertFalse(any('FOR UPDATE' in sql for sql in queries))

    def test_saved_explanation_requires_matching_context_hash_and_identity(self):
        for change in ('hash','revision','node','citation'):
            with self.subTest(change=change):
                self.cur.reset_mock()
                self.prepare_detail()
                context={'question':'Explain', 'selected_node_id':'a',
                         'source_revision':fixture()['source']['revision'], 'nodes':[{'id':'a'}]}
                if change=='revision': context['source_revision']='wrong'
                if change=='node': context['selected_node_id']='b'
                raw=json.dumps(context)
                digest=hashlib.sha256(raw.encode()).hexdigest()
                if change=='hash': digest='0'*64
                response={'summary':'Draft','observations':[], 'unknowns':[]}
                if change=='citation': response['observations']=[{'text':'Not supplied','node_ids':['b']}]
                with self.assertRaises(HTTPException) as caught:
                    self.repo.save_explanation(ORG,'alice',SNAPSHOT,'a','Qwen3-32B','Explain',digest,response,raw)
                self.assertEqual(caught.exception.detail,'CODE_EXPLANATION_INVALID')
                self.assertFalse(any('INSERT INTO architecture.explanations' in call.args[0] for call in self.cur.execute.call_args_list))


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.repo=MagicMock()
        self.repo.ingest.return_value={'record':ce._record(record_row()),'duplicate':False}
        self.repo.list_snapshots.return_value={'snapshots':[],'truncated':False}
        fake_app=types.SimpleNamespace(scoped_connection=None, require_portal_role=None,
            portal_audit=None, tenant_context=lambda:(ORG,'alice'))
        self.app=FastAPI()
        with patch.dict(sys.modules, {'app':fake_app}), patch.object(ce,'ExplorerRepository',return_value=self.repo):
            ce.install_code_explorer(self.app)
        self.client=TestClient(self.app)
        self.headers={'X-Kalisec-Request':'1','Content-Type':'application/json'}

    def test_private_import_and_mutation_header(self):
        response=self.client.post('/api/code-explorer/snapshots',json={'application_id':APP,'snapshot':fixture()},headers=self.headers)
        self.assertEqual(response.status_code,201)
        self.assertEqual(response.headers['cache-control'],'no-store')
        response=self.client.post('/api/code-explorer/snapshots',json={'application_id':APP,'snapshot':fixture()})
        self.assertEqual(response.status_code,403)
        self.assertEqual(response.headers['cache-control'],'no-store')

    def test_auth_checked_before_body_validation(self):
        self.repo.authorize.side_effect=HTTPException(403,'Denied')
        response=self.client.post('/api/code-explorer/snapshots',content='invalid',headers=self.headers)
        self.assertEqual(response.status_code,403)
        self.repo.ingest.assert_not_called()

    def test_declared_and_actual_body_caps(self):
        response=self.client.post('/api/code-explorer/snapshots',content='{}',headers={**self.headers,'Content-Length':str(ce.MAX_BODY_BYTES+1)})
        self.assertEqual(response.status_code,413)
        response=self.client.post('/api/code-explorer/snapshots',content=' '* (ce.MAX_BODY_BYTES+1),headers=self.headers)
        self.assertEqual(response.status_code,413)

    def test_duplicate_json_keys_do_not_get_silently_overwritten(self):
        response=self.client.post('/api/code-explorer/snapshots',content='{"application_id":"a","application_id":"b","snapshot":{}}',headers=self.headers)
        self.assertEqual(response.status_code,422)


if __name__ == '__main__':
    unittest.main()
