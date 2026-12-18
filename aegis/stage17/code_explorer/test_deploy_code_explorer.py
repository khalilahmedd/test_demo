import copy
import unittest
from unittest.mock import patch
import deploy_code_explorer as deployment
import rollback_code_explorer as rollback


def core(image='localhost/aegis/core:stage14-qwen3-json-v5'):
    return {'metadata': {'resourceVersion': '1'}, 'spec': {'replicas': 1,
        'template': {'spec': {'nodeSelector': {'kubernetes.io/hostname': deployment.NODE},
            'containers': [{'name': 'core', 'image': image, 'imagePullPolicy': 'IfNotPresent'}]}}}}


class DeploymentChecks(unittest.TestCase):
    def test_accepts_both_known_bases_and_rejects_unreviewed_version(self):
        for image in deployment.ALLOWED_IMAGES:
            self.assertEqual(deployment.validate_core(core(image)), 0)
        with self.assertRaises(RuntimeError):
            deployment.validate_core(core('localhost/aegis/core:unknown'))

    def test_rejects_extra_replicas_or_local_image_wrong_node(self):
        item = core()
        item['spec']['replicas'] = 2
        with self.assertRaises(RuntimeError):
            deployment.validate_core(item)
        item = core()
        item['spec']['template']['spec']['nodeSelector']['kubernetes.io/hostname'] = 'different-node'
        with self.assertRaises(RuntimeError):
            deployment.validate_core(item)

    def test_preserves_larger_ingress_limit_and_unlimited(self):
        self.assertEqual(deployment.upload_limit('12m'), '12m')
        self.assertEqual(deployment.upload_limit('0'), '0')
        self.assertEqual(deployment.upload_limit('1m'), '3m')
        self.assertEqual(deployment.upload_limit(None), '3m')
        with self.assertRaises(RuntimeError):
            deployment.upload_limit('invalid')

    def test_keeps_larger_existing_memory(self):
        result = deployment.memory_plan({'resources': {'requests': {'memory': '2Gi'}, 'limits': {'memory': '4Gi'}}})
        self.assertFalse(result['memory_changed'])

    def test_rollback_preserves_independently_changed_image(self):
        changes, notices = rollback._core_changes(core('localhost/aegis/core:later'),
            {'old_image': 'localhost/aegis/core:stage14-qwen3-json-v5', 'new_image': deployment.NEW_IMAGE})
        self.assertEqual(changes, [])
        self.assertTrue(notices)

    def test_json_patch_always_has_resource_version_precondition(self):
        with patch.object(deployment, 'run') as run:
            deployment.patch('deployment', 'aegis-core', core(), [{'op': 'add', 'path': '/test', 'value': 'value'}])
            import json
            payload = json.loads(run.call_args.args[1])
            self.assertEqual(payload[0], {'op': 'test', 'path': '/metadata/resourceVersion', 'value': '1'})


if __name__ == '__main__':
    unittest.main()
