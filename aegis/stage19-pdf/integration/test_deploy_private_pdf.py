"""Forward-upgrade preservation, sanitized probes and owned recovery invariants."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE/file)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


deploy = load('pdf_deploy_test_module', 'deploy_private_pdf.py')
rollback = load('pdf_rollback_test_module', 'rollback_private_pdf.py')
drain = load('pdf_drain_test_module', 'wait_for_work.py')


def core(image=None, owner=None):
    value = {'metadata': {'uid': 'core-uid', 'resourceVersion': '1', 'annotations': {'kalisec.io/runtime-temp-fix': 'existing-tmp-owner'}},
        'spec': {'replicas': 1, 'template': {'metadata': {'labels': {'app': 'aegis-core'}}, 'spec': {
            'nodeSelector': {'kubernetes.io/hostname': deploy.NODE}, 'securityContext': {'runAsUser': 999, 'runAsNonRoot': True},
            'containers': [{'name': 'sidecar', 'image': 'independent:1'}, {'name': 'core', 'image': image or deploy.BASE_IMAGE,
                'imagePullPolicy': 'IfNotPresent', 'env': [{'name': 'UNCHANGED', 'value': 'retained'}],
                'securityContext': {'readOnlyRootFilesystem': True, 'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}},
                'resources': {'requests': {'memory': '512Mi', 'cpu': '100m'}, 'limits': {'memory': '2Gi', 'cpu': '2'}},
                'volumeMounts': [{'name': 'kalisec-core-tmp', 'mountPath': '/tmp'}, {'name': 'secret', 'mountPath': '/etc/private', 'readOnly': True}]}],
            'volumes': [{'name': 'kalisec-core-tmp', 'emptyDir': {'sizeLimit': '512Mi'}}, {'name': 'secret', 'secret': {'secretName': 'retained'}}]}}}}
    if owner is not None: value['metadata']['annotations'][deploy.MARKER] = owner
    return value


TAIL = '/* KALIL_ASSESSMENT_CONTEXT_V1 */\nevidenceOverlay();'
HEAD = ('function renderKnowledge( function api( X-Kalisec-Request function route(\n'
        '/* KALIL_CODE_EXPLORER_V1 */ code();\n/* KALIL_SOURCE_INTAKE_V1 */ source();\n')
OVERLAY = (PACKAGE/'pdf_library/report_library.js').read_text()


def web(script=None, owner=None):
    value = {'metadata': {'uid': 'web-uid', 'resourceVersion': '1', 'annotations': {'unrelated': 'keep'}},
             'data': {'app.js': HEAD+TAIL if script is None else script, 'index.html': 'existing UI', 'styles.css': 'existing styles'}}
    if owner is not None: value['metadata']['annotations'][deploy.MARKER] = owner
    return value


def state():
    return {'old_image': deploy.BASE_IMAGE, 'new_image': deploy.NEW_IMAGE, 'core_uid': 'core-uid', 'web_uid': 'web-uid',
            'old_web_sha256': hashlib.sha256(b'old').hexdigest(), 'new_web_sha256': hashlib.sha256(b'new').hexdigest(),
            'release_uuid': 'a'*32}


def apply_ops(resource, operations):
    result = copy.deepcopy(resource)
    for operation in operations:
        keys = [k.replace('~1', '/').replace('~0', '~') for k in operation['path'].split('/')[1:]]
        parent = result
        for key in keys[:-1]: parent = parent[int(key)] if isinstance(parent, list) else parent[key]
        key = int(keys[-1]) if isinstance(parent, list) else keys[-1]
        if operation['op'] == 'test':
            if parent[key] != operation['value']: raise AssertionError('test failed')
        elif operation['op'] == 'remove': del parent[key]
        else: parent[key] = copy.deepcopy(operation['value'])
    return result


class DeploymentGuards(unittest.TestCase):
    def test_base_constraints_preserve_every_existing_field(self):
        value = core(); before = copy.deepcopy(value)
        self.assertEqual(deploy.validate_core(value), 1)
        self.assertEqual(value, before)
        mutations = [lambda c: c['spec'].update(replicas=2),
            lambda c: c['spec']['template']['spec']['nodeSelector'].clear(),
            lambda c: c['spec']['template']['spec']['containers'][1].update(image='stage18'),
            lambda c: c['spec']['template']['spec']['containers'][1].update(args=['--workers=2']),
            lambda c: c['spec']['template']['spec']['containers'][1].update(env=[{'name': 'WEB_CONCURRENCY', 'valueFrom': {}}]),
            lambda c: c['spec']['template']['spec']['containers'][1]['securityContext'].update(readOnlyRootFilesystem=False),
            lambda c: c['spec']['template']['spec']['containers'][1]['resources']['limits'].update(memory='1Gi')]
        for mutate in mutations:
            changed = core(); mutate(changed)
            with self.assertRaises(RuntimeError): deploy.validate_core(changed)

    def test_larger_memory_is_not_reduced(self):
        value = core(); value['spec']['template']['spec']['containers'][1]['resources'].update(requests={'memory': '2Gi'}, limits={'memory': '8Gi'})
        before = copy.deepcopy(value); deploy.validate_core(value); self.assertEqual(value, before)

    def test_template_and_uid_drift_are_rejected(self):
        original = core()
        changed = core(); changed['spec']['template']['spec']['containers'][1]['env'].append({'name': 'LATER', 'value': 'keep'})
        with self.assertRaises(RuntimeError): deploy.unchanged_core(original, changed)
        changed = core(); changed['spec']['template']['spec']['volumes'][0]['emptyDir']['sizeLimit'] = '1Gi'
        with self.assertRaises(RuntimeError): deploy.unchanged_core(original, changed)
        changed = core(); changed['metadata']['uid'] = 'replaced'
        with self.assertRaises(RuntimeError): deploy.unchanged_core(original, changed)
        deploy.unchanged_core(original, core(deploy.NEW_IMAGE), deploy.NEW_IMAGE)

    def test_owned_patch_changes_image_and_own_annotation_only(self):
        original = core(); token = 'a'*32
        ops = deploy.owned_operations(original, [{'op': 'replace', 'path': '/spec/template/spec/containers/1/image', 'value': deploy.NEW_IMAGE}], token)
        result = apply_ops(original, ops)
        expected = core(deploy.NEW_IMAGE, token)
        self.assertEqual(result, expected)
        self.assertEqual(original, core())
        with self.assertRaises(RuntimeError): deploy.owned_operations(result, [], 'b'*32)
        no_annotations = core(); del no_annotations['metadata']['annotations']
        result = apply_ops(no_annotations, deploy.owned_operations(no_annotations, [], token))
        self.assertEqual(result['metadata']['annotations'], {deploy.MARKER: token})

    def test_patch_always_tests_resource_version(self):
        with patch.object(deploy, 'run') as run:
            deploy.patch('deployment', 'aegis-core', core(), [])
        self.assertEqual(json.loads(run.call_args.args[1])[0], {'op': 'test', 'path': '/metadata/resourceVersion', 'value': '1'})

    def test_ui_preserves_all_prior_content_and_rejects_partial_pdf(self):
        with patch.object(deploy, 'STAGE19_SHA', hashlib.sha256(TAIL.encode()).hexdigest()):
            before = web(); original = copy.deepcopy(before)
            old, new = deploy.web_with_overlay(before, OVERLAY)
            self.assertTrue(new.startswith(old)); self.assertEqual(before, original)
            for addition in ('\n(function klPdfInstall()', '\nKALIL_PDF_LIBRARY_V1', '\nKALIL_PDF_LIBRARY_V2', '\nchanged'):
                changed = web(); changed['data']['app.js'] += addition
                with self.assertRaises(RuntimeError): deploy.web_with_overlay(changed, OVERLAY)
            with self.assertRaises(RuntimeError): deploy.web_with_overlay(web(owner='other'), OVERLAY)
            changed = web(); changed['binaryData'] = {'large': 'eA=='*300000}
            with self.assertRaises((RuntimeError, ValueError)): deploy.web_with_overlay(changed, OVERLAY)
            changed = web(); changed['data']['unrelated-large'] = 'x'*850000
            with self.assertRaises(RuntimeError): deploy.web_with_overlay(changed, OVERLAY)

    def test_local_wheel_and_overlay_match_reviewed_contract(self):
        self.assertEqual(hashlib.sha256(OVERLAY.encode()).hexdigest(), deploy.PDF_SHA)
        self.assertEqual(deploy.verify_wheel(PACKAGE).name, deploy.WHEEL_NAME)

    def test_ingress_checked_but_never_mutated(self):
        for value in ('16m', '32m', '0', '1g'):
            current = ingress(value); before = copy.deepcopy(current)
            deploy.validate_ingress(current); self.assertEqual(current, before)
        for value in ('12m', '', 'invalid'):
            with self.assertRaises(RuntimeError): deploy.validate_ingress(ingress(value))

    def test_metadata_refuses_every_partial_installation(self):
        empty = dict.fromkeys(('documents', 'pages', 'guard', 'indexes', 'migration'), False)
        with patch.object(deploy, 'psql', return_value=json.dumps(empty).encode()): deploy.metadata_absent('primary')
        for key in empty:
            changed = dict(empty); changed[key] = True
            with patch.object(deploy, 'psql', return_value=json.dumps(changed).encode()):
                with self.assertRaises(RuntimeError): deploy.metadata_absent('primary')

    def test_migration_checks_are_inside_transaction(self):
        with patch.object(deploy, 'metadata_absent'), patch.object(deploy, 'psql') as psql:
            deploy.migrate('primary', PACKAGE/'pdf_library/V005__private_report_library.sql')
        sql = psql.call_args.args[1]
        self.assertLess(sql.index('BEGIN;'), sql.index('PDF database state changed'))
        self.assertLess(sql.index('PDF database state changed'), sql.index('CREATE TABLE'))
        self.assertLess(sql.index('Private report column grants are invalid'), sql.index('COMMIT;'))

    def test_builder_uses_existing_offline_image_with_no_service_token(self):
        spec = deploy.builder_manifest()['spec']
        self.assertFalse(spec['automountServiceAccountToken'])
        self.assertEqual(spec['containers'][0]['imagePullPolicy'], 'Never')
        self.assertEqual(spec['nodeSelector'], {'kubernetes.io/hostname': deploy.NODE})

    def test_wrong_base_stops_before_commands_backup_or_mutation(self):
        with patch.object(deploy.shutil, 'which', return_value='/fake/tool'), patch.object(deploy, 'get', return_value=core('stage18')), \
                patch.object(deploy, 'run') as run, patch.object(deploy, 'save_backup') as backup, patch.object(deploy, 'patch') as patched:
            with self.assertRaises(RuntimeError): deploy.main(PACKAGE, Path('/unused'))
        run.assert_not_called(); backup.assert_not_called(); patched.assert_not_called()


def ingress(value='16m'):
    return {'metadata': {'annotations': {'nginx.ingress.kubernetes.io/proxy-body-size': value}},
            'spec': {'rules': [{'http': {'paths': [{'path': '/api'}]}}]}}


class ProbeTest(unittest.TestCase):
    def execute_probe(self, installed=False, role=('aegis_runtime', False, False), tables=None, modules=None, database_error=None, temp_error=None):
        app_module, reasoner, pypdf = ModuleType('app'), ModuleType('ai_reasoner'), ModuleType('pypdf')
        paths = ['/api/source-code/uploads', '/api/source-code/connectors', '/api/code-explorer/snapshots',
                 '/api/code-explorer/snapshots/{snapshot_id}/explain', '/api/assessment-context/capabilities']
        if installed: paths += ['/api/report-library/documents', '/api/report-library/search']
        app_module.app = SimpleNamespace(routes=[SimpleNamespace(path=p) for p in paths],
            state=SimpleNamespace(source_intake_repository=object(), assessment_context_repository=object()))
        reasoner.OUTPUT_CONTRACT = 'fixed-operation-keys-v5'; pypdf.__version__ = '7.4.1'
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, query):
                if database_error is not None: raise database_error
                self.query = query
            def fetchone(self): return role if 'current_user' in self.query else (tables if tables is not None else (installed, installed))
        @contextmanager
        def connection(_): yield SimpleNamespace(cursor=Cursor)
        app_module.scoped_connection = connection
        present = modules or dict.fromkeys(('report_library', 'pdf_worker', 'pypdf'), installed)
        output = io.StringIO()
        with patch.dict(sys.modules, {'app': app_module, 'ai_reasoner': reasoner, 'pypdf': pypdf}), \
                patch('importlib.util.find_spec', side_effect=lambda name: object() if present.get(name) else None), redirect_stdout(output):
            if temp_error:
                with patch('tempfile.TemporaryFile', side_effect=temp_error): exec(deploy.PROBE.replace('__INSTALLED__', repr(installed)), {})
            else: exec(deploy.PROBE.replace('__INSTALLED__', repr(installed)), {})
        raw = output.getvalue(); self.assertTrue(raw.startswith(deploy.SENTINEL))
        return json.loads(raw[len(deploy.SENTINEL):]), raw

    def test_actual_temporary_roundtrip_and_both_install_states(self):
        for installed in (False, True):
            result, _ = self.execute_probe(installed); self.assertTrue(result['ok']); self.assertTrue(result['tmp_ok'])

    def test_role_failure_and_db_error_do_not_print_sensitive_messages(self):
        result, _ = self.execute_probe(role=('postgres', True, True))
        self.assertFalse(result['ok']); self.assertEqual(result['effective_role'], 'postgres')
        class DatabaseError(Exception): sqlstate = '08006'
        result, raw = self.execute_probe(database_error=DatabaseError('password=SECRET host=PRIVATE'))
        self.assertEqual(result['sqlstate'], '08006'); self.assertNotIn('SECRET', raw); self.assertNotIn('PRIVATE', raw)

    def test_partial_module_and_table_presence_are_fail_closed(self):
        result, _ = self.execute_probe(modules={'report_library': True})
        self.assertFalse(result['ok']); self.assertEqual(result['phase'], 'pdf_presence')
        result, _ = self.execute_probe(tables=(True, False))
        self.assertFalse(result['ok']); self.assertEqual(result['phase'], 'database_metadata')

    def test_temporary_file_failure_is_separate(self):
        result, _ = self.execute_probe(temp_error=PermissionError('sensitive path'))
        self.assertEqual(result['phase'], 'temporary_file'); self.assertEqual(result['class'], 'PermissionError')

    def test_kubectl_probe_uses_named_core_and_discards_startup_output(self):
        raw = b'ordinary startup log\n' + deploy.SENTINEL.encode() + b'{"ok":true,"phase":"complete"}\n'
        with patch.object(deploy, 'run', return_value=raw) as run, redirect_stdout(io.StringIO()) as output:
            deploy.probe()
        self.assertIn('-c', run.call_args.args[0]); self.assertEqual(run.call_args.args[0][run.call_args.args[0].index('-c')+1], 'core')
        self.assertNotIn('startup', output.getvalue())


class RollbackTest(unittest.TestCase):
    def test_restore_only_owned_fields_preserves_tmp_security_and_other_metadata(self):
        owned = state(); current = core(deploy.NEW_IMAGE, owned['release_uuid'])
        ops, notes = rollback.core_changes(current, owned)
        self.assertFalse(notes); self.assertEqual(apply_ops(current, ops), core())
        current_web = web('new', owned['release_uuid'])
        ops, notes = rollback.web_changes(current_web, owned, 'old')
        self.assertFalse(notes); self.assertEqual(apply_ops(current_web, ops), web('old'))

    def test_same_image_without_owned_marker_or_with_other_owner_is_retained(self):
        owned = state()
        self.assertEqual(rollback.core_changes(core(deploy.NEW_IMAGE), owned), ([], []))
        ops, notes = rollback.core_changes(core(deploy.NEW_IMAGE, 'b'*32), owned)
        self.assertFalse(ops); self.assertTrue(notes)
        self.assertEqual(rollback.web_changes(web('new'), owned, 'old'), ([], []))
        self.assertFalse(rollback.web_changes(web('new', 'b'*32), owned, 'old')[0])

    def test_resource_replacement_or_unrelated_image_script_is_not_overwritten(self):
        owned = state()
        for current in (core('independent', owned['release_uuid']), core(deploy.NEW_IMAGE, owned['release_uuid'])):
            if current['spec']['template']['spec']['containers'][1]['image'] == deploy.NEW_IMAGE: current['metadata']['uid'] = 'new-uid'
            self.assertFalse(rollback.core_changes(current, owned)[0])
        self.assertFalse(rollback.web_changes(web('changed', owned['release_uuid']), owned, 'old')[0])

    def test_conflict_refetch_cannot_remove_new_owner(self):
        owned = state(); failure = subprocess.CalledProcessError(1, ['kubectl'], stderr=b'test failed password=SECRET')
        with patch.object(rollback, 'get', side_effect=[core(deploy.NEW_IMAGE, owned['release_uuid']), core(deploy.NEW_IMAGE, 'b'*32)]), \
                patch.object(rollback, 'patch', side_effect=failure) as patched:
            changed, notes = rollback.restore('deployment', 'aegis-core', lambda c: rollback.core_changes(c, owned))
        self.assertFalse(changed); self.assertTrue(notes); self.assertEqual(patched.call_count, 1)
        self.assertNotIn('SECRET', rollback.describe(failure))


class DrainTest(unittest.TestCase):
    def test_source_and_evidence_jobs_both_prevent_idle(self):
        queries = []
        class Repository:
            def __init__(self, count): self.count = count
            @contextmanager
            def connection(self, org, subject):
                @contextmanager
                def cursor():
                    yield SimpleNamespace(execute=lambda sql, params: queries.append((sql, params)), fetchone=lambda: (self.count,))
                yield SimpleNamespace(cursor=cursor)
        self.assertEqual(drain.jobs_busy(Repository(2), 'organization', 'owner', Repository(3)), 5)
        self.assertIn('source_intake.jobs', queries[0][0]); self.assertIn('assessment_context.jobs', queries[1][0])
        self.assertEqual(queries[0][1], ('organization', 'owner'))

    def test_drain_refuses_a_different_configured_model_endpoint(self):
        app = ModuleType('app'); app.app = SimpleNamespace(state=SimpleNamespace(source_intake_repository=object(), assessment_context_repository=object()))
        values = {'LOCAL_ORG_ID': 'org', 'LOCAL_USERNAME': 'owner', 'KALIL_QWEN_ENABLED': 'true', 'KALIL_QWEN_URL': 'https://unexpected.invalid'}
        with patch.dict(sys.modules, {'app': app}), patch.dict(os.environ, values), patch.object(drain.urllib.request, 'build_opener') as opener:
            with self.assertRaises(RuntimeError): drain.main()
        opener.assert_not_called()


class PipelineTest(unittest.TestCase):
    def run_pipeline(self, mode):
        resources = {'aegis-core': core(), 'kalisec-web-html': web(), 'aegis-core-ingress': ingress()}
        original = copy.deepcopy(resources)
        def get(kind, name, namespace=None):
            if kind == 'cluster': return {'status': {'currentPrimary': 'fictional-primary'}}
            return copy.deepcopy(resources['aegis-core-ingress' if kind == 'ingress' else name])
        def patcher(kind, name, current, operations):
            if mode == 'conflict' and kind == 'deployment':
                resources[name] = core(deploy.NEW_IMAGE, 'b'*32)
                raise subprocess.CalledProcessError(1, ['kubectl'], stderr=b'test failed')
            resources[name] = apply_ops(resources[name], operations)
        def runner(args, data=None, **kwargs):
            if 'rollback_private_pdf.py' in ' '.join(args):
                with patch.object(rollback, 'get', side_effect=get), patch.object(rollback, 'patch', side_effect=patcher), patch.object(rollback, 'run', return_value=b''):
                    if rollback.main(Path(args[2]), recovery=True): raise subprocess.CalledProcessError(1, ['rollback'])
            return b''
        def drained(_):
            if mode == 'drift': resources['aegis-core']['spec']['template']['spec']['containers'][1]['env'].append({'name': 'INDEPENDENT', 'value': 'keep'})
        def probed(installed=False):
            if installed and mode == 'failed_postcheck': raise RuntimeError('Postcheck failed')
            return {'ok': True}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(deploy.shutil, 'which', return_value='/fake/tool'), \
             patch.object(deploy, 'STAGE19_SHA', hashlib.sha256(TAIL.encode()).hexdigest()), \
             patch.object(deploy, 'get', side_effect=get), patch.object(deploy, 'patch', side_effect=patcher), \
             patch.object(deploy, 'run', side_effect=runner) as run, patch.object(deploy, 'probe', side_effect=probed), \
             patch.object(deploy, 'drain', side_effect=drained), patch.object(deploy, 'rollout'), \
             patch.object(deploy, 'metadata_absent'), patch.object(deploy, 'migrate') as migrate, \
             patch.object(deploy, 'psql'), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            backup = Path(directory)/'backup'
            if mode == 'success': deploy.main(PACKAGE, backup)
            else:
                with self.assertRaises((RuntimeError, subprocess.CalledProcessError)): deploy.main(PACKAGE, backup)
            saved = json.loads((backup/'rollback-state.json').read_text())
            self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
            self.assertEqual((backup/'rollback-state.json').stat().st_mode & 0o777, 0o600)
            recovery_count = sum('rollback_private_pdf.py' in ' '.join(call.args[0]) for call in run.call_args_list)
            return resources, original, saved, migrate.call_count, recovery_count

    def test_success_preserves_all_fields_except_owned_image_ui_and_markers(self):
        resources, original, saved, migrations, recovered = self.run_pipeline('success')
        self.assertEqual(resources['aegis-core'], core(deploy.NEW_IMAGE, saved['release_uuid']))
        self.assertEqual(resources['aegis-core-ingress'], original['aegis-core-ingress'])
        self.assertTrue(resources['kalisec-web-html']['data']['app.js'].startswith(original['kalisec-web-html']['data']['app.js']))
        self.assertTrue(saved['migration_applied']); self.assertEqual((migrations, recovered), (1, 0))

    def test_failed_postcheck_recovers_application_keeps_migration_record(self):
        resources, original, saved, migrations, recovered = self.run_pipeline('failed_postcheck')
        self.assertEqual(resources, original); self.assertTrue(saved['migration_applied'])
        self.assertEqual((migrations, recovered), (1, 1))

    def test_drift_stops_before_database_or_application_mutation(self):
        resources, original, saved, migrations, recovered = self.run_pipeline('drift')
        self.assertEqual((migrations, recovered), (0, 0)); self.assertFalse(saved['migration_attempted'])
        self.assertEqual(resources['kalisec-web-html'], original['kalisec-web-html'])

    def test_uncertain_cas_recovery_keeps_another_release_on_identical_image(self):
        resources, original, saved, migrations, recovered = self.run_pipeline('conflict')
        self.assertEqual(resources['aegis-core'], core(deploy.NEW_IMAGE, 'b'*32))
        self.assertEqual(resources['kalisec-web-html'], original['kalisec-web-html'])
        self.assertEqual(recovered, 1)


if __name__ == '__main__': unittest.main()
