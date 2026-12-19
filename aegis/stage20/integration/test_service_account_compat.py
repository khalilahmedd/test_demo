"""Regressions for the supported legacy identity and manager-token boundary.

These tests use fictional Kubernetes objects only. No cluster is contacted.
"""
import copy
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    'stage20_identity_fixture', HERE / 'test_deploy_integrations.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
deploy = fixture.deploy
rollback = fixture.rollback


def legacy_core():
    current = fixture.core()
    pod = current['spec']['template']['spec']
    pod['containers'] = [c for c in pod['containers'] if c['name'] == 'core']
    pod.update(serviceAccountName='aegis-core', serviceAccount='aegis-core',
               automountServiceAccountToken=False)
    return current


def account(name='aegis-core'):
    return {
        'apiVersion': 'v1', 'kind': 'ServiceAccount',
        'metadata': {'name': name, 'namespace': deploy.NS,
                     'uid': 'sa-' + name, 'resourceVersion': '1'},
        'automountServiceAccountToken': False,
    }


def secret(name, kind='Opaque', version='1'):
    return {
        'apiVersion': 'v1', 'kind': 'Secret',
        'metadata': {'name': name, 'namespace': deploy.NS,
                     'uid': 'secret-' + name, 'resourceVersion': version},
        'type': kind,
    }


def references(current):
    return {name: secret(name) for name in deploy.secret_references(
        current['spec']['template']['spec'])}


class LegacyAccountContract(unittest.TestCase):
    def test_legacy_profile_transitions_and_rolls_back_exactly(self):
        original = legacy_core()
        before = copy.deepcopy(original)
        self.assertEqual(deploy.base_account_name(original['spec']['template']['spec']),
                         'aegis-core')
        deploy.validate_base_identity(original, account(), references(original))
        changed, state = fixture.prepared(original)
        deploy.review_preview(original, changed, fixture.TOKEN)
        operations, notices = rollback.core_changes(changed, state)
        self.assertFalse(notices)
        self.assertEqual(fixture.apply_ops(changed, operations), original)
        self.assertEqual(original, before)
        self.assertEqual(changed['spec']['template']['spec']['serviceAccountName'],
                         deploy.ACCOUNT)

    def test_legacy_account_alias_forms_are_accepted(self):
        for removed in (None, 'serviceAccount', 'serviceAccountName'):
            with self.subTest(removed=removed):
                pod = legacy_core()['spec']['template']['spec']
                if removed:
                    pod.pop(removed)
                self.assertEqual(deploy.base_account_name(pod), 'aegis-core')

    def test_default_profile_alias_forms_remain_supported(self):
        for fields in ({}, {'serviceAccountName': 'default'},
                       {'serviceAccount': 'default'},
                       {'serviceAccountName': 'default', 'serviceAccount': 'default'}):
            with self.subTest(fields=fields):
                pod = fixture.core()['spec']['template']['spec']
                pod.update(fields)
                self.assertEqual(deploy.base_account_name(pod), 'default')

    def test_unknown_or_conflicting_accounts_fail_without_mutation(self):
        variants = [
            {'serviceAccountName': 'independently-managed'},
            {'serviceAccountName': 'aegis-core', 'serviceAccount': 'default'},
            {'serviceAccountName': 'default', 'serviceAccount': 'aegis-core'},
        ]
        for fields in variants:
            with self.subTest(fields=fields):
                current = legacy_core()
                pod = current['spec']['template']['spec']
                pod.pop('serviceAccountName', None)
                pod.pop('serviceAccount', None)
                pod.update(fields)
                before = copy.deepcopy(current)
                with self.assertRaises(RuntimeError):
                    deploy.deployment_operations(current, fixture.TOKEN)
                self.assertEqual(current, before)

    def test_legacy_requires_explicit_pod_automount_false(self):
        for value in (None, True, 'false'):
            with self.subTest(value=value):
                current = legacy_core()
                pod = current['spec']['template']['spec']
                if value is None:
                    pod.pop('automountServiceAccountToken')
                else:
                    pod['automountServiceAccountToken'] = value
                with self.assertRaises(RuntimeError):
                    deploy.validate_core(current)

    def test_custom_legacy_containers_and_init_containers_need_review(self):
        for field in ('containers', 'initContainers', 'ephemeralContainers'):
            with self.subTest(field=field):
                current = legacy_core()
                current['spec']['template']['spec'].setdefault(field, []).append(
                    {'name': 'independent-agent', 'image': 'fixture.invalid/agent:1'})
                with self.assertRaises(RuntimeError):
                    deploy.validate_core(current)


class TokenIsolation(unittest.TestCase):
    def test_old_token_projection_rejected_for_default_and_legacy_accounts(self):
        # A projected token follows the Pod identity after a change. Its mount
        # location must not let an older projection escape the new boundary.
        for factory in (fixture.core, legacy_core):
            for mount_path in ('/var/run/secrets/kubernetes.io/serviceaccount',
                               '/unrelated/credential', '/another/token'):
                with self.subTest(factory=factory.__name__, mount_path=mount_path):
                    current = factory()
                    pod = current['spec']['template']['spec']
                    pod['volumes'].append({'name': 'prior-token', 'projected': {
                        'sources': [{'serviceAccountToken': {'path': 'token'}}]}})
                    core = next(c for c in pod['containers'] if c['name'] == 'core')
                    core['volumeMounts'].append({'name': 'prior-token',
                                                'mountPath': mount_path})
                    before = copy.deepcopy(current)
                    with self.assertRaises(RuntimeError):
                        deploy.deployment_operations(current, fixture.TOKEN)
                    self.assertEqual(current, before)

    def test_projection_is_rejected_even_when_no_mount_is_visible(self):
        current = legacy_core()
        current['spec']['template']['spec']['volumes'].append({
            'name': 'unmounted-token', 'projected': {'sources': [
                {'serviceAccountToken': {'path': 'token', 'audience': 'fixture'}}]}})
        with self.assertRaises(RuntimeError):
            deploy.validate_core(current)

    def test_csi_identity_volume_requires_review(self):
        for factory in (fixture.core, legacy_core):
            with self.subTest(factory=factory.__name__):
                current = factory()
                current['spec']['template']['spec']['volumes'].append({
                    'name': 'external-identity',
                    'csi': {'driver': 'fixture.example.test', 'readOnly': True}})
                with self.assertRaises(RuntimeError):
                    deploy.validate_core(current)

    def test_token_secret_references_are_rejected(self):
        current = legacy_core()
        descriptors = references(current)
        descriptors[deploy.SOURCE_SECRET]['type'] = 'kubernetes.io/service-account-token'
        with self.assertRaises(RuntimeError):
            deploy.validate_base_identity(current, account(), descriptors)

    def test_normal_projected_secret_remains_supported(self):
        current = legacy_core()
        current['spec']['template']['spec']['volumes'].append({
            'name': 'application-certificate', 'projected': {'sources': [
                {'secret': {'name': 'fixture-certificate'}}]}})
        deploy.validate_core(current)
        deploy.validate_base_identity(current, account(), references(current))


class IdentityResourceContract(unittest.TestCase):
    def test_legacy_account_requires_automount_false(self):
        for value in (None, True):
            with self.subTest(value=value):
                current, existing = legacy_core(), account()
                if value is None:
                    existing.pop('automountServiceAccountToken')
                else:
                    existing['automountServiceAccountToken'] = value
                with self.assertRaises(RuntimeError):
                    deploy.validate_base_identity(current, existing, references(current))

    def test_workload_identity_account_annotation_stops_transition(self):
        current, existing = legacy_core(), account()
        existing['metadata']['annotations'] = {
            'eks.amazonaws.com/role-arn': 'arn:aws:iam::000000000000:role/fixture'}
        with self.assertRaises(RuntimeError):
            deploy.validate_base_identity(current, existing, references(current))

    def test_apply_metadata_does_not_turn_the_standard_account_into_custom_identity(self):
        current, existing = legacy_core(), account()
        existing['metadata']['annotations'] = {
            'kubectl.kubernetes.io/last-applied-configuration': json.dumps(account())}
        deploy.validate_base_identity(current, existing, references(current))

    def test_custom_identity_labels_or_pod_annotations_require_review(self):
        for target, field, key in (
            ('account', 'labels', 'azure.workload.identity/use'),
            ('pod', 'labels', 'azure.workload.identity/use'),
            ('pod', 'annotations', 'eks.amazonaws.com/role-arn'),
        ):
            with self.subTest(target=target, field=field):
                current, existing = legacy_core(), account()
                metadata = (existing['metadata'] if target == 'account' else
                            current['spec']['template']['metadata'])
                metadata.setdefault(field, {})[key] = 'fixture-identity'
                with self.assertRaises(RuntimeError):
                    deploy.validate_base_identity(current, existing, references(current))

    def test_known_application_labels_and_restart_annotations_are_retained(self):
        current, existing = legacy_core(), account()
        existing['metadata']['labels'] = {'app': 'aegis-core',
                                          'app.kubernetes.io/name': 'kalisec'}
        current['spec']['template']['metadata'].update(
            labels={'app': 'aegis-core', 'app.kubernetes.io/name': 'kalisec',
                    'kalisec.io/runtime-profile': 'fixture'},
            annotations={'kubectl.kubernetes.io/restartedAt': '2026-12-19T08:00:00Z',
                         'kalisec.io/review': 'fixture'})
        before = copy.deepcopy((current, existing))
        deploy.validate_base_identity(current, existing, references(current))
        self.assertEqual((current, existing), before)

    def test_inherited_image_pull_secrets_stop_without_changing_account(self):
        for explicit in (None, []):
            with self.subTest(explicit=explicit):
                current, existing = legacy_core(), account()
                if explicit is not None:
                    current['spec']['template']['spec']['imagePullSecrets'] = explicit
                existing['imagePullSecrets'] = [{'name': 'private-registry'}]
                before = copy.deepcopy((current, existing))
                with self.assertRaises(RuntimeError):
                    deploy.validate_base_identity(current, existing, references(current))
                self.assertEqual((current, existing), before)

    def test_explicit_pod_pull_secrets_survive_transition_and_rollback(self):
        current, existing = legacy_core(), account()
        pod = current['spec']['template']['spec']
        pod['imagePullSecrets'] = [{'name': 'explicit-registry'}]
        existing['imagePullSecrets'] = [{'name': 'unused-account-default'}]
        descriptors = references(current)
        descriptors['explicit-registry']['type'] = 'kubernetes.io/dockerconfigjson'
        deploy.validate_base_identity(current, existing, descriptors)
        changed, state = fixture.prepared(current)
        self.assertEqual(changed['spec']['template']['spec']['imagePullSecrets'],
                         [{'name': 'explicit-registry'}])
        operations, notices = rollback.core_changes(changed, state)
        self.assertFalse(notices)
        self.assertEqual(fixture.apply_ops(changed, operations), current)

    def test_secret_references_cover_all_supported_pod_reference_sites(self):
        pod = {
            'volumes': [
                {'name': 'plain', 'secret': {'secretName': 'volume-secret'}},
                {'name': 'projected', 'projected': {'sources': [
                    {'secret': {'name': 'projected-secret'}},
                    {'configMap': {'name': 'not-a-secret'}}]}},
            ],
            'imagePullSecrets': [{'name': 'pull-secret'}],
            'containers': [{'name': 'core',
                'env': [{'name': 'VALUE', 'valueFrom': {'secretKeyRef': {
                    'name': 'env-secret', 'key': 'value'}}}],
                'envFrom': [{'secretRef': {'name': 'envfrom-secret'}}]}],
            'initContainers': [{'name': 'init', 'envFrom': [
                {'secretRef': {'name': 'init-secret'}}]}],
            'ephemeralContainers': [{'name': 'debug', 'env': [
                {'name': 'TOKEN', 'valueFrom': {'secretKeyRef': {
                    'name': 'ephemeral-secret', 'key': 'token'}}}]}],
        }
        self.assertEqual(deploy.secret_references(pod), {
            'volume-secret', 'projected-secret', 'pull-secret', 'env-secret',
            'envfrom-secret', 'init-secret', 'ephemeral-secret'})

    def test_identity_snapshot_is_read_only_and_detects_resource_revisions(self):
        current = legacy_core()
        objects = {('serviceaccount', 'aegis-core'): account()}
        objects.update({('secret', name): value for name, value in references(current).items()})
        def getter(kind, name, optional=False):
            return copy.deepcopy(objects.get((kind.lower(), name)))
        with patch.object(deploy, 'get', side_effect=getter) as fetched, \
             patch.object(deploy, 'secret_descriptor', side_effect=lambda name: getter('secret', name)), \
             patch.object(deploy, 'create') as created, \
             patch.object(deploy, 'patch') as patched, \
             redirect_stdout(io.StringIO()) as stdout, \
             redirect_stderr(io.StringIO()) as stderr:
            initial = deploy.identity_snapshot(current)
            self.assertEqual(initial, deploy.identity_snapshot(current))
            objects[('serviceaccount', 'aegis-core')]['metadata']['resourceVersion'] = '2'
            self.assertNotEqual(initial, deploy.identity_snapshot(current))
            objects[('serviceaccount', 'aegis-core')]['metadata']['resourceVersion'] = '1'
            objects[('secret', deploy.SOURCE_SECRET)]['metadata']['resourceVersion'] = '2'
            self.assertNotEqual(initial, deploy.identity_snapshot(current))
            self.assertGreater(fetched.call_count, 0)
            created.assert_not_called()
            patched.assert_not_called()
        self.assertIsInstance(initial, dict)
        self.assertEqual(stdout.getvalue() + stderr.getvalue(), '')

    def test_identity_snapshot_never_returns_or_prints_secret_payloads(self):
        current = legacy_core()
        sensitive = 'FICTIONAL_SECRET_PAYLOAD_MUST_NOT_APPEAR'
        objects = {('serviceaccount', 'aegis-core'): account()}
        for name, value in references(current).items():
            value['data'] = {'token': sensitive}
            value['stringData'] = {'password': sensitive}
            objects[('secret', name)] = value
        def getter(kind, name, optional=False):
            return copy.deepcopy(objects.get((kind.lower(), name)))
        with patch.object(deploy, 'get', side_effect=getter), \
             patch.object(deploy, 'secret_descriptor', side_effect=lambda name: getter('secret', name)), \
             redirect_stdout(io.StringIO()) as stdout, \
             redirect_stderr(io.StringIO()) as stderr:
            result = deploy.identity_snapshot(current)
        serialized = json.dumps(result) + stdout.getvalue() + stderr.getvalue()
        self.assertNotIn(sensitive, serialized)
        self.assertNotIn('stringData', json.dumps(result))

    def test_optional_missing_secret_is_distinguished_from_required_secret(self):
        current = legacy_core()
        deploy.validate_base_identity(current, account(), {deploy.SOURCE_SECRET: None})
        current['spec']['template']['spec']['volumes'][-1]['secret'].pop('optional')
        with self.assertRaises(RuntimeError):
            deploy.validate_base_identity(current, account(), {deploy.SOURCE_SECRET: None})

    def test_optional_reference_is_required_if_any_other_consumer_requires_it(self):
        current = legacy_core()
        pod = current['spec']['template']['spec']
        pod['containers'][0]['env'].append({'name': 'SECOND_USE', 'valueFrom': {
            'secretKeyRef': {'name': deploy.SOURCE_SECRET, 'key': 'fixture'}}})
        self.assertFalse(deploy.secret_reference_requirements(pod)[deploy.SOURCE_SECRET])
        with self.assertRaises(RuntimeError):
            deploy.validate_base_identity(current, account(), {deploy.SOURCE_SECRET: None})

    def test_secret_descriptor_requests_only_type_and_resource_identity(self):
        with patch.object(deploy, 'run', return_value=b'fixture-uid\n3\nOpaque\n') as invoked:
            result = deploy.secret_descriptor('fixture-secret')
        args = invoked.call_args.args[0]
        self.assertIn('--ignore-not-found', args)
        self.assertEqual(result['metadata']['uid'], 'fixture-uid')
        expression = next(value for value in args if value.startswith('jsonpath='))
        self.assertIn('.metadata.uid', expression)
        self.assertIn('.metadata.resourceVersion', expression)
        self.assertIn('.type', expression)
        self.assertNotIn('.data', expression)


if __name__ == '__main__':
    unittest.main()
