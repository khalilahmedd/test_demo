import copy
import hashlib
import unittest
import deploy_source_intake as deploy
import rollback_source_intake as rollback


def core():
    return {'spec':{'replicas':1,'template':{'spec':{
        'nodeSelector':{'kubernetes.io/hostname':deploy.NODE},
        'containers':[{'name':'core','image':'localhost/aegis/core:stage17-code-explorer-v1',
                       'imagePullPolicy':'IfNotPresent','volumeMounts':[{'name':'existing','mountPath':'/data'}]}],
        'volumes':[{'name':'existing','emptyDir':{}}]}}}}


class DeploymentTest(unittest.TestCase):
    def test_stage17_only_and_single_process_guard(self):
        data=core();self.assertEqual(deploy.validate_core(data),0)
        data['spec']['replicas']=2
        with self.assertRaises(RuntimeError):deploy.validate_core(data)
        data=core();data['spec']['template']['spec']['containers'][0]['args']=['uvicorn','app:app','--workers','2']
        with self.assertRaises(RuntimeError):deploy.validate_core(data)

    def test_mount_collision_is_not_overwritten(self):
        data=core();data['spec']['template']['spec']['volumes'].append(deploy.SOURCE_VOLUMES[0])
        with self.assertRaises(RuntimeError):deploy.add_source_mounts(data,0)

    def test_larger_existing_memory_and_ingress_limits_survive(self):
        value=deploy.memory_plan({'resources':{'requests':{'memory':'3Gi'},'limits':{'memory':'4Gi'}}})
        self.assertFalse(value['memory_changed'])
        self.assertEqual(deploy.upload_limit('32m'),'32m')
        self.assertEqual(deploy.upload_limit('0'),'0')
        self.assertEqual(deploy.upload_limit('3m'),'16m')

    def test_rollback_removes_only_exact_installer_owned_mounts(self):
        data=core();pod=data['spec']['template']['spec'];container=pod['containers'][0]
        container['image']=deploy.NEW_IMAGE
        container['volumeMounts']+=copy.deepcopy(deploy.SOURCE_MOUNTS)
        pod['volumes']+=copy.deepcopy(deploy.SOURCE_VOLUMES)
        pod['volumes'][1]['configMap']['name']='changed-independently'
        state={'old_image':'localhost/aegis/core:stage17-code-explorer-v1','new_image':deploy.NEW_IMAGE,
               'source_volumes':deploy.SOURCE_VOLUMES,'source_mounts':deploy.SOURCE_MOUNTS}
        ops,notices=rollback._core_changes(data,state)
        removed=[op['path'] for op in ops if op['op']=='remove']
        self.assertNotIn('/spec/template/spec/volumes/1',removed)
        self.assertIn('/spec/template/spec/volumes/2',removed)
        self.assertTrue(notices)

    def test_rollback_keeps_volume_needed_by_modified_mount_or_sidecar(self):
        data=core();pod=data['spec']['template']['spec'];container=pod['containers'][0]
        container['image']=deploy.NEW_IMAGE
        container['volumeMounts']+=copy.deepcopy(deploy.SOURCE_MOUNTS)
        container['volumeMounts'][1]['mountPath']='/custom-path'
        pod['volumes']+=copy.deepcopy(deploy.SOURCE_VOLUMES)
        pod['containers'].append({'name':'new-sidecar','image':'example:1',
            'volumeMounts':[{'name':'kalisec-source-secrets','mountPath':'/sidecar-path'}]})
        state={'old_image':'localhost/aegis/core:stage17-code-explorer-v1','new_image':deploy.NEW_IMAGE,
               'source_volumes':deploy.SOURCE_VOLUMES,'source_mounts':deploy.SOURCE_MOUNTS}
        ops,notices=rollback._core_changes(data,state)
        removed=[op['path'] for op in ops if op['op']=='remove']
        self.assertFalse(any(path.startswith('/spec/template/spec/volumes/') for path in removed))
        self.assertTrue(any(op['op']=='replace' and op['path'].endswith('/image') for op in ops))
        self.assertTrue(notices)


if __name__=='__main__':unittest.main()
