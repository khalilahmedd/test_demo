import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('configure_gitlab',Path(__file__).parents[1]/'configure-gitlab.py')
configure=importlib.util.module_from_spec(spec)
spec.loader.exec_module(configure)


class ConfigureTest(unittest.TestCase):
    def test_existing_connector_cannot_be_repointed_before_new_credentials_are_read(self):
        old={'schema_version':'kalisec.sources.v1','connectors':[
            {'id':'demo','label':'Demo','base_url':'https://first.example.internal','project_id':1,
             'token_file':'/etc/kalisec-source-secrets/demo.token','ca_file':None}]}
        objects={('deployment','aegis-core'):{'spec':{'template':{'spec':{'containers':[
            {'name':'core','image':'localhost/aegis/core:stage18-source-intake-v1'}]}}}},
            ('configmap',configure.CONFIG_NAME):{'data':{'connectors.json':json.dumps(old)}},
            ('secret',configure.SECRET_NAME):{'data':{'demo.token':'previous'}}}
        argv=['configure-gitlab.py','--id','demo','--label','Demo','--base-url',
              'https://second.example.internal','--project-id','2']
        with patch.object(sys,'argv',argv),patch.object(configure,'get_resource',side_effect=lambda kind,name:objects[(kind,name)]),patch.object(configure.getpass,'getpass') as prompt,patch.object(configure,'write_data') as write:
            with self.assertRaisesRegex(ValueError,'different GitLab host or project'):
                configure.main()
        prompt.assert_not_called();write.assert_not_called()

    def test_secret_data_is_sent_on_stdin_without_last_applied_annotation(self):
        with patch.object(configure.subprocess,'run') as run:
            configure.write_data('Secret','demo',None,{'key':'synthetic-base64'})
        args=run.call_args.args[0]
        self.assertNotIn('synthetic-base64',' '.join(args))
        payload=json.loads(run.call_args.kwargs['input'])
        self.assertEqual(payload['data']['key'],'synthetic-base64')
        self.assertNotIn('annotations',payload['metadata'])
        self.assertIn('create',args)


if __name__=='__main__':unittest.main()
