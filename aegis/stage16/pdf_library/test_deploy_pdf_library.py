"""Offline checks for the installer decisions that can change running resources."""
import copy
import unittest

import deploy_pdf_library as deploy

class DeploymentPlanningTests(unittest.TestCase):
    def test_original_small_core_gets_room_for_one_parser(self):
        container={'resources':{'limits':{'memory':'512Mi','cpu':'1'},
                                'requests':{'memory':'128Mi','cpu':'100m'}}}
        before=copy.deepcopy(container)
        state=deploy.memory_plan(container)
        self.assertEqual(state['new_memory_limits_value'],'1Gi')
        self.assertEqual(state['new_memory_requests_value'],'256Mi')
        ops=deploy.add_memory_patch(container,0,state)
        self.assertEqual(container,before)
        self.assertTrue(all(op['path'].endswith('/memory') for op in ops))

    def test_larger_existing_memory_is_preserved(self):
        state=deploy.memory_plan({'resources':{'limits':{'memory':'4Gi'},'requests':{'memory':'2Gi'}}})
        self.assertFalse(state['memory_changed'])
        self.assertEqual(state['new_memory_limits_value'],'4Gi')
        self.assertEqual(state['new_memory_requests_value'],'2Gi')

    def test_decimal_quantities_are_compared_numerically(self):
        self.assertGreater(deploy.quantity_bytes('2000M'),deploy.quantity_bytes('1Gi'))
        self.assertEqual(deploy.quantity_bytes('1e9'),deploy.quantity_bytes('1000M'))
        self.assertEqual(deploy.quantity_bytes('1000m'),1)
        with self.assertRaises(RuntimeError): deploy.quantity_bytes('unknown')

    def test_memory_change_during_build_is_not_overwritten(self):
        original={'resources':{'limits':{'memory':'512Mi'},'requests':{'memory':'128Mi'}}}
        state=deploy.memory_plan(original)
        changed={'resources':{'limits':{'memory':'2Gi'},'requests':{'memory':'128Mi'}}}
        with self.assertRaises(RuntimeError): deploy.add_memory_patch(changed,0,state)

    def test_absent_resources_are_added_in_order(self):
        state=deploy.memory_plan({})
        ops=deploy.add_memory_patch({},1,state)
        self.assertEqual(ops[0],{'op':'add','path':'/spec/template/spec/containers/1/resources','value':{}})
        self.assertEqual(ops[1]['path'],'/spec/template/spec/containers/1/resources/limits')
        self.assertEqual(ops[-1]['value'],'256Mi')

    def test_larger_request_without_limit_is_not_lowered(self):
        state=deploy.memory_plan({'resources':{'requests':{'memory':'2Gi'}}})
        self.assertEqual(state['new_memory_requests_value'],'2Gi')
        self.assertEqual(state['new_memory_limits_value'],'2Gi')

if __name__=='__main__': unittest.main()
