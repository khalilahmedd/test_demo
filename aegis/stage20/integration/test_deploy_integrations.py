"""Settings upgrade isolation, preservation, ownership and recovery invariants."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
PACKAGE=HERE.parent
TOKEN='a'*32


def load(name,file):
    spec=importlib.util.spec_from_file_location(name,HERE/file); module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


deploy=load('stage20_deploy_test','deploy_integrations.py')
rollback=load('stage20_rollback_test','rollback_integrations.py')
app_patch=load('stage20_app_patch_test','patch_app.py')


def core():
    return {'metadata':{'uid':'core-uid','resourceVersion':'1','annotations':{'kalisec.io/runtime-temp-fix':'tmp-owner','kalisec.io/private-pdf-release':'pdf-owner'}},
        'spec':{'replicas':1,'template':{'metadata':{'labels':{'app':'aegis-core'}},'spec':{
            'nodeSelector':{'kubernetes.io/hostname':deploy.NODE},'securityContext':{'runAsUser':999,'runAsNonRoot':True},
            'containers':[{'name':'existing-sidecar','image':'independent:1'}, {'name':'core','image':deploy.BASE_IMAGE,
                'imagePullPolicy':'IfNotPresent','env':[{'name':'UNCHANGED','value':'keep'}],
                'securityContext':{'readOnlyRootFilesystem':True,'allowPrivilegeEscalation':False,'capabilities':{'drop':['ALL']}},
                'resources':{'requests':{'cpu':'100m','memory':'512Mi'},'limits':{'cpu':'2','memory':'2Gi'}},
                'volumeMounts':[{'name':'kalisec-core-tmp','mountPath':'/tmp'},{'name':'kalisec-source-secrets','mountPath':'/etc/kalisec-source-secrets','readOnly':True}]}],
            'volumes':[{'name':'kalisec-core-tmp','emptyDir':{'sizeLimit':'512Mi'}},{'name':'kalisec-source-secrets','secret':{'secretName':'kalisec-source-credentials','optional':True}}]}}}}


def apply_ops(resource,operations):
    result=copy.deepcopy(resource)
    for op in operations:
        keys=[k.replace('~1','/').replace('~0','~') for k in op['path'].split('/')[1:]]; parent=result
        for key in keys[:-1]: parent=parent[int(key)] if isinstance(parent,list) else parent[key]
        key=keys[-1]
        if isinstance(parent,list): key=len(parent) if key=='-' else int(key)
        if op['op']=='test':
            if parent[key]!=op['value']: raise AssertionError('test failed')
        elif op['op']=='remove': del parent[key]
        elif isinstance(parent,list) and op['op']=='add': parent.insert(key,copy.deepcopy(op['value']))
        else: parent[key]=copy.deepcopy(op['value'])
    return result


def prepared(original=None):
    original=original or core(); pod=original['spec']['template']['spec']; container=next(c for c in pod['containers'] if c['name']=='core')
    current=apply_ops(original,deploy.deployment_operations(original,TOKEN)); newpod=current['spec']['template']['spec']
    state={'old_image':deploy.BASE_IMAGE,'new_image':deploy.NEW_IMAGE,'release_uuid':TOKEN,'core_uid':'core-uid','web_uid':'web-uid',
        'old_web_sha256':hashlib.sha256(b'old').hexdigest(),'new_web_sha256':hashlib.sha256(b'new').hexdigest(),
        'old_pod_fields':{k:{'present':k in pod,'value':pod.get(k)} for k in deploy.POD_FIELDS},
        'had_volumes':'volumes' in pod,'had_core_mounts':'volumeMounts' in container,'created_resources':[],
        'manager':copy.deepcopy(next(c for c in newpod['containers'] if c['name']==deploy.MANAGER)),
        'volumes':copy.deepcopy([v for v in newpod['volumes'] if v['name'] in {v['name'] for v in deploy.VOLUMES}]),
        'core_mounts':copy.deepcopy(deploy.MOUNTS)}
    return current,state


STAGE19='/* KALIL_ASSESSMENT_CONTEXT_V1 */\nevidence();'
PDF='/* KALIL_PDF_LIBRARY_V2 */\npdf();\n'+ '\n'.join(prior for prior,_ in deploy.PDF_COPY_UPDATES)
HEAD='function renderSettings( function api( X-Kalisec-Request function route(\n/* KALIL_CODE_EXPLORER_V1 */\n/* KALIL_SOURCE_INTAKE_V1 */\n'
OVERLAY='/* KALIL_INTEGRATIONS_V1 */\nsettings();\n/* KALIL_REPORT_CONTEXT_V1 */\nreports();'


def web(script=None,owner=None):
    value={'metadata':{'uid':'web-uid','resourceVersion':'1','annotations':{'independent':'keep'}},
        'data':{'app.js':HEAD+STAGE19+'\n\n'+PDF if script is None else script,'index.html':'existing page'}}
    if owner is not None: value['metadata']['annotations'][deploy.MARKER]=owner
    return value


def optional_object(kind,name,data=None):
    value={'apiVersion':'v1','kind':kind,'metadata':{'uid':kind+'-'+name,'resourceVersion':'1','name':name,'namespace':deploy.NS},'data':data or {}}
    if kind=='Secret': value['type']='Opaque'
    return value


class DeploymentGuards(unittest.TestCase):
    def test_only_exact_pdf_v2_base_and_single_worker_supported(self):
        original=core(); before=copy.deepcopy(original); self.assertEqual(deploy.validate_core(original),1); self.assertEqual(original,before)
        mutations=[lambda p:p['containers'][1].update(image='localhost/aegis/core:stage19-assessment-context-v1'),
            lambda p:p.update(hostPID=True),lambda p:p.update(hostNetwork=True),lambda p:p.update(shareProcessNamespace=True),
            lambda p:p['nodeSelector'].clear(),lambda p:p['containers'][1].update(args=['--workers','2']),
            lambda p:p['containers'][1].update(env=[{'name':'WEB_CONCURRENCY','valueFrom':{}}]),
            lambda p:p['containers'][1]['securityContext'].update(readOnlyRootFilesystem=False),
            lambda p:p['containers'][1]['resources']['limits'].update(memory='1Gi')]
        for change in mutations:
            changed=core(); change(changed['spec']['template']['spec'])
            with self.assertRaises(RuntimeError): deploy.validate_core(changed)

    def test_manager_token_is_not_mounted_in_core_or_existing_sidecar(self):
        changed,_=prepared(); pod=changed['spec']['template']['spec']
        core_container=next(c for c in pod['containers'] if c['name']=='core'); manager=next(c for c in pod['containers'] if c['name']==deploy.MANAGER)
        self.assertFalse(pod['automountServiceAccountToken']); self.assertEqual(pod['serviceAccountName'],deploy.ACCOUNT)
        self.assertNotIn('kalisec-integrations-api',{m['name'] for m in core_container['volumeMounts']})
        self.assertIn('kalisec-integrations-api',{m['name'] for m in manager['volumeMounts']})
        self.assertEqual(pod['containers'][0],core()['spec']['template']['spec']['containers'][0])
        self.assertNotIn('ports',manager)
        self.assertIn('127.0.0.1:8766',manager['readinessProbe']['exec']['command'][-1])
        self.assertNotIn('httpGet',manager['readinessProbe'])

    def test_unreviewed_service_accounts_fail_before_changes(self):
        for key in ('serviceAccountName','serviceAccount'):
            current=core(); current['spec']['template']['spec'][key]='externally-authorized'
            before=copy.deepcopy(current)
            with self.assertRaises(RuntimeError): deploy.deployment_operations(current,TOKEN)
            self.assertEqual(current,before)

    def test_server_defaults_are_allowed_but_unrelated_mutation_is_not(self):
        original=core(); preview,_=prepared(original); manager=preview['spec']['template']['spec']['containers'][-1]
        manager.update(terminationMessagePath='/dev/termination-log',terminationMessagePolicy='File')
        for key in ('readinessProbe','livenessProbe','startupProbe'): manager[key]['successThreshold']=1
        deploy.review_preview(original,preview,TOKEN)
        for mode in ('env','manager','volume','ownership'):
            changed=copy.deepcopy(preview); pod=changed['spec']['template']['spec']
            if mode=='env': pod['containers'][1]['env'].append({'name':'INJECTED','value':'no'})
            if mode=='manager': pod['containers'][-1]['securityContext']['privileged']=True
            if mode=='volume': pod['volumes'][-1]['projected']['sources'].append({'secret':{'name':'unrelated'}})
            if mode=='ownership': changed['metadata']['annotations'][deploy.MARKER]='b'*32
            with self.assertRaises(RuntimeError): deploy.review_preview(original,changed,TOKEN)

    def test_added_fields_preserve_qwen_source_tmp_identity_and_resources(self):
        original=core(); changed,state=prepared(original); changed_core=next(c for c in changed['spec']['template']['spec']['containers'] if c['name']=='core')
        old_core=original['spec']['template']['spec']['containers'][1]
        for field in ('resources','securityContext','env'): self.assertEqual(changed_core[field],old_core[field])
        self.assertEqual(changed_core['volumeMounts'][:len(old_core['volumeMounts'])],old_core['volumeMounts'])
        self.assertEqual(changed['spec']['template']['spec']['securityContext'],original['spec']['template']['spec']['securityContext'])
        for key,value in original['metadata']['annotations'].items(): self.assertEqual(changed['metadata']['annotations'][key],value)

    def test_names_and_mount_collisions_stop_without_mutating(self):
        mutations=[lambda p:p['volumes'].append(copy.deepcopy(deploy.VOLUMES[0])),
            lambda p:p['containers'].append({'name':deploy.MANAGER}),
            lambda p:p['containers'][1]['volumeMounts'].append({'name':'other','mountPath':'/etc'}),
            lambda p:p['containers'][0].update(volumeMounts=[{'name':'kalisec-integrations-api','mountPath':'/other'}])]
        for change in mutations:
            value=core(); change(value['spec']['template']['spec']); before=copy.deepcopy(value)
            with self.assertRaises(RuntimeError): deploy.deployment_operations(value,TOKEN)
            self.assertEqual(value,before)

    def test_roles_have_only_three_named_get_patch_resources(self):
        plan=deploy.support_plan(TOKEN,None,None,None,{'schema_version':'kalisec.integrations-policy.v1','origins':[]})
        role=next(document for document,_ in plan if document['kind']=='Role')
        rules=role['rules']; self.assertEqual(len(rules),2)
        self.assertEqual(set(rules[0]['resourceNames']),{deploy.SOURCE_CONFIG,deploy.POLICY})
        self.assertEqual(rules[1]['resourceNames'],[deploy.SOURCE_SECRET])
        for rule in rules: self.assertEqual(set(rule['verbs']),{'get','patch'}); self.assertEqual(rule['apiGroups'],[''])
        self.assertNotIn('*',json.dumps(role)); self.assertNotIn('list',json.dumps(role))
        self.assertEqual([r for r in plan if r[0]['metadata']['name']==deploy.SOURCE_SECRET][0][1],True)

    def test_existing_connector_resources_are_not_recreated_or_modified(self):
        config=optional_object('ConfigMap',deploy.SOURCE_CONFIG); secret=optional_object('Secret',deploy.SOURCE_SECRET); policy=optional_object('ConfigMap',deploy.POLICY)
        before=copy.deepcopy((config,secret,policy))
        plan=deploy.support_plan(TOKEN,config,secret,policy,{})
        self.assertEqual((config,secret,policy),before)
        self.assertFalse(any(d['metadata']['name'] in (deploy.SOURCE_CONFIG,deploy.SOURCE_SECRET,deploy.POLICY) for d,_ in plan))

    def test_overlay_requires_exact_evidence_and_pdf_and_preserves_prior_ui(self):
        with patch.object(deploy,'STAGE19_SHA',hashlib.sha256(STAGE19.encode()).hexdigest()),patch.object(deploy,'PDF_SHA',hashlib.sha256(PDF.encode()).hexdigest()):
            original=web(); before=copy.deepcopy(original); old,new=deploy.web_with_overlay(original,OVERLAY)
            expected=old
            for prior,current in deploy.PDF_COPY_UPDATES: expected=expected.replace(prior,current,1)
            self.assertTrue(new.startswith(expected)); self.assertEqual(original,before)
            for text in (original['data']['app.js']+'changed',HEAD+STAGE19,original['data']['app.js']+'\n/* KALIL_INTEGRATIONS_V1 */'):
                with self.assertRaises(RuntimeError): deploy.web_with_overlay(web(text),OVERLAY)
            with self.assertRaises(RuntimeError): deploy.web_with_overlay(web(owner='other'),OVERLAY)
            with self.assertRaises(RuntimeError): deploy.web_with_overlay(original,OVERLAY.replace(deploy.REPORT_MARKER,'missing'))

    def test_pdf_copy_updates_are_exact_and_original_rollback_source_is_retained(self):
        with patch.object(deploy,'STAGE19_SHA',hashlib.sha256(STAGE19.encode()).hexdigest()),patch.object(deploy,'PDF_SHA',hashlib.sha256(PDF.encode()).hexdigest()):
            original=web(); old,new=deploy.web_with_overlay(original,OVERLAY)
            self.assertEqual(old,original['data']['app.js'])
            for prior,current in deploy.PDF_COPY_UPDATES:
                self.assertEqual(old.count(prior),1); self.assertNotIn(prior,new); self.assertEqual(new.count(current),1)
            for prior,_ in deploy.PDF_COPY_UPDATES:
                # Even if a reviewed predecessor digest were accidentally changed,
                # each exact trusted copy string is still required once.
                changed=PDF.replace(prior,'missing')
                with patch.object(deploy,'PDF_SHA',hashlib.sha256(changed.encode()).hexdigest()):
                    with self.assertRaises(RuntimeError): deploy.web_with_overlay(web(HEAD+STAGE19+'\n\n'+changed),OVERLAY)

    def test_dry_run_and_live_patch_both_use_resource_version_cas(self):
        for dry in (False,True):
            with patch.object(deploy,'run',return_value=b'{}') as run: deploy.patch('deployment','aegis-core',core(),[],dry)
            self.assertEqual(json.loads(run.call_args.args[1])[0],{'op':'test','path':'/metadata/resourceVersion','value':'1'})
            self.assertEqual('--dry-run=server' in run.call_args.args[0],dry)

    def test_builder_cleanup_handles_uncertain_create_and_guards_replacement(self):
        value=deploy.builder_manifest(TOKEN); value['metadata'].update(uid='builder-uid',resourceVersion='7')
        with patch.object(deploy,'get',return_value=value),patch.object(deploy,'run',return_value=b'') as run:
            deploy.cleanup_builder(TOKEN,None)
        self.assertEqual(json.loads(run.call_args.args[1])['preconditions'],{'uid':'builder-uid','resourceVersion':'7'})
        for token,uid in (('b'*32,'builder-uid'),(TOKEN,'replaced-uid')):
            with patch.object(deploy,'get',return_value=value),patch.object(deploy,'run') as run:
                with self.assertRaises(RuntimeError): deploy.cleanup_builder(token,uid)
                run.assert_not_called()


class PolicyTest(unittest.TestCase):
    def setUp(self): self.common=deploy.common_module(PACKAGE)

    def test_empty_initial_policy_is_valid_and_existing_origins_are_reused(self):
        value=deploy.initial_policy(self.common,None,None,[]); self.assertEqual(value['origins'],[])
        config=optional_object('ConfigMap',deploy.SOURCE_CONFIG,{'connectors.json':json.dumps({'schema_version':'kalisec.sources.v1','connectors':[
            {'base_url':'https://gitlab.example.internal/'},{'base_url':'https://gitlab.example.internal'}]})})
        value=deploy.initial_policy(self.common,config,None,['https://other.example.internal'])
        self.assertEqual({x['base_url'] for x in value['origins']},{'https://gitlab.example.internal','https://other.example.internal'})

    def test_existing_policy_is_never_reset_or_merged_silently(self):
        value={'schema_version':'kalisec.integrations-policy.v1','origins':[{'id':'owned','label':'Approved','base_url':'https://gitlab.example.internal'}]}
        current=optional_object('ConfigMap',deploy.POLICY,{'policy.json':json.dumps(value)}); before=copy.deepcopy(current)
        self.assertEqual(deploy.initial_policy(self.common,None,current,[]),value); self.assertEqual(current,before)
        with self.assertRaises(RuntimeError): deploy.initial_policy(self.common,None,current,['https://new.example.internal'])

    def test_invalid_origin_is_rejected_without_echoing_credentials(self):
        for origin in ('http://plain.invalid','https://user:SECRET@example.invalid','https://example.invalid/path'):
            with self.assertRaises(Exception) as caught: deploy.initial_policy(self.common,None,None,[origin])
            self.assertNotIn('SECRET',str(caught.exception))


class RollbackTest(unittest.TestCase):
    def test_full_owned_rollback_restores_original_pod_exactly(self):
        original=core(); current,state=prepared(original); ops,notes=rollback.core_changes(current,state)
        self.assertFalse(notes); self.assertEqual(apply_ops(current,ops),original)
        ops,notes=rollback.web_changes(web('new',TOKEN),state,'old'); self.assertFalse(notes)
        self.assertEqual(apply_ops(web('new',TOKEN),ops),web('old'))

    def test_existing_default_service_account_fields_are_restored(self):
        original=core(); original['spec']['template']['spec'].update(serviceAccountName='default',serviceAccount='default',automountServiceAccountToken=False)
        current,state=prepared(original); ops,notes=rollback.core_changes(current,state)
        self.assertFalse(notes); self.assertEqual(apply_ops(current,ops),original)

    def test_independent_unowned_additions_survive_rollback(self):
        current,state=prepared(); pod=current['spec']['template']['spec']
        pod['volumes'].append({'name':'independent','emptyDir':{}})
        pod['containers'].append({'name':'new-sidecar','image':'keep:1'})
        current['metadata']['annotations']['another']='keep'
        ops,notes=rollback.core_changes(current,state); self.assertFalse(notes); result=apply_ops(current,ops)
        self.assertIn({'name':'independent','emptyDir':{}},result['spec']['template']['spec']['volumes'])
        self.assertIn({'name':'new-sidecar','image':'keep:1'},result['spec']['template']['spec']['containers'])
        self.assertEqual(result['metadata']['annotations']['another'],'keep')

    def test_changed_owned_fields_or_foreign_mounts_stop_rollback(self):
        for mode in ('manager','mount','account','consumer','owner','uid'):
            current,state=prepared(); pod=current['spec']['template']['spec']
            if mode=='manager': pod['containers'][-1]['resources']['limits']['memory']='256Mi'
            if mode=='mount': pod['containers'][1]['volumeMounts'][-1]['readOnly']=False
            if mode=='account': pod['serviceAccountName']='independent'
            if mode=='consumer': pod['containers'][0]['volumeMounts']=[{'name':'kalisec-integrations-api','mountPath':'/token'}]
            if mode=='owner': current['metadata']['annotations'][deploy.MARKER]='b'*32
            if mode=='uid': current['metadata']['uid']='replaced'
            ops,notes=rollback.core_changes(current,state); self.assertFalse(ops); self.assertTrue(notes)

    def test_core_on_identical_image_without_matching_owner_is_retained(self):
        current,state=prepared(); del current['metadata']['annotations'][deploy.MARKER]
        self.assertFalse(rollback.core_changes(current,state)[0]); self.assertTrue(rollback.core_changes(current,state)[1])
        self.assertEqual(rollback.web_changes(web('new'),state,'old'),([],[]))

    def test_conflict_retry_refetches_and_preserves_new_owner(self):
        current,state=prepared(); other=copy.deepcopy(current); other['metadata']['annotations'][deploy.MARKER]='b'*32
        error=subprocess.CalledProcessError(1,['kubectl'],stderr=b'test failed SECRET')
        with patch.object(rollback,'get',side_effect=[current,other]),patch.object(rollback,'patch',side_effect=error) as patched:
            changed,notes=rollback.restore('deployment','aegis-core',lambda c:rollback.core_changes(c,state))
        self.assertFalse(changed); self.assertTrue(notes); self.assertEqual(patched.call_count,1); self.assertNotIn('SECRET',rollback.describe(error))

    def test_cleanup_retains_source_data_and_edited_policy(self):
        _,state=prepared(); resources={}; entries=[]
        for kind,name in (('ConfigMap',deploy.SOURCE_CONFIG),('Secret',deploy.SOURCE_SECRET),('ConfigMap',deploy.POLICY),('Role',deploy.ACCOUNT)):
            value=deploy.resource(kind,name,TOKEN,data={}); value['metadata'].update(uid=name+'-uid',resourceVersion='1')
            entry={'kind':kind,'name':name,'uid':value['metadata']['uid'],'signature':deploy.signature(value),'retain':False}
            entries.append(entry); resources[name]=value
        resources[deploy.POLICY]['data']={'policy.json':'user added server'}; state['created_resources']=entries
        with patch.object(rollback,'get',side_effect=lambda kind,name,optional=False:resources[name]),patch.object(rollback,'delete_owned') as deleted,redirect_stdout(io.StringIO()):
            failures=rollback.cleanup_support(state)
        self.assertFalse(failures); self.assertEqual(deleted.call_count,1); self.assertEqual(deleted.call_args.args[1]['kind'],'Role')

    def test_delete_uses_uid_and_resource_version_preconditions(self):
        current=deploy.resource('Role',deploy.ACCOUNT,TOKEN,rules=[]); current['metadata'].update(uid='role-uid',resourceVersion='7')
        with patch.object(rollback,'run',return_value=b'{}') as run:
            rollback.delete_owned(current,{'kind':'Role','name':deploy.ACCOUNT})
        options=json.loads(run.call_args.args[1]); self.assertEqual(options['preconditions'],{'uid':'role-uid','resourceVersion':'7'})
        self.assertIn('--raw',run.call_args.args[0]); self.assertIn('/apis/rbac.authorization.k8s.io/v1/namespaces/kalisec-core/roles/'+deploy.ACCOUNT,run.call_args.args[0])


class PipelineTest(unittest.TestCase):
    def exercise(self,mode):
        resources={('deployment','aegis-core'):core(),('configmap','kalisec-web-html'):web(),
            ('configmap','kube-root-ca.crt'):optional_object('ConfigMap','kube-root-ca.crt',{'ca.crt':'fixture CA'}),
            ('serviceaccount','default'):{'apiVersion':'v1','kind':'ServiceAccount',
                'metadata':{'name':'default','namespace':deploy.NS,'uid':'sa-default','resourceVersion':'1'},
                'automountServiceAccountToken':False}}
        if mode=='legacy-success':
            pod=resources[('deployment','aegis-core')]['spec']['template']['spec']
            pod['containers']=[c for c in pod['containers'] if c['name']=='core']
            pod.update(serviceAccountName='aegis-core',serviceAccount='aegis-core',automountServiceAccountToken=False)
            resources[('serviceaccount','aegis-core')]=copy.deepcopy(resources[('serviceaccount','default')])
            resources[('serviceaccount','aegis-core')]['metadata'].update(name='aegis-core',uid='sa-aegis-core')
        before=copy.deepcopy(resources); creations=[]; deletions=[]; history=[]
        def getter(kind,name,optional=False): return copy.deepcopy(resources.get((kind.lower(),name)))
        def creator(document,dry=False):
            value=copy.deepcopy(document); key=(document['kind'].lower(),document['metadata']['name'])
            value['metadata'].update(uid='uid-'+document['metadata']['name'],resourceVersion='1')
            history.append(('create-dry' if dry else 'create',key))
            if not dry:
                if key in resources: raise subprocess.CalledProcessError(1,['kubectl'])
                resources[key]=value; creations.append(key)
                if key==('rolebinding',deploy.ACCOUNT):
                    if mode=='late-sa-drift':
                        resources[('serviceaccount','default')]['metadata']['resourceVersion']='2'
                    if mode=='late-secret-drift':
                        resources[('secret',deploy.SOURCE_SECRET)]['metadata']['resourceVersion']='2'
            return copy.deepcopy(value)
        def patcher(kind,name,current,operations,dry=False):
            key=(kind.lower(),name); value=apply_ops(current,operations); history.append(('patch-dry' if dry else 'patch',key))
            if not dry and mode=='conflict' and kind=='deployment':
                value['metadata']['annotations'][deploy.MARKER]='b'*32; resources[key]=value
                raise subprocess.CalledProcessError(1,['kubectl'],stderr=b'test failed')
            if not dry: resources[key]=value
            return copy.deepcopy(value)
        def deleted(current,entry):
            key=(entry['kind'].lower(),entry['name']); deletions.append(key); resources.pop(key,None)
        def runner(args,data=None,**kwargs):
            if 'rollback_integrations.py' in ' '.join(args):
                with patch.object(rollback,'get',side_effect=getter),patch.object(rollback,'patch',side_effect=patcher),patch.object(rollback,'run',return_value=b''),patch.object(rollback,'delete_owned',side_effect=deleted):
                    if rollback.main(Path(args[2]),True): raise subprocess.CalledProcessError(1,['rollback'])
            return b''
        def probed(installed=False):
            if installed and mode=='postcheck': raise RuntimeError('Postcheck failed')
        def drained(_):
            if mode=='drift': resources[('deployment','aegis-core')]['spec']['template']['spec']['containers'][1]['env'].append({'name':'NEW','value':'keep'})
            if mode=='sa-drift': resources[('serviceaccount','default')]['metadata']['resourceVersion']='2'
            if mode=='secret-created-during-build':
                resources[('secret',deploy.SOURCE_SECRET)]=optional_object('Secret',deploy.SOURCE_SECRET)
        # The pipeline uses actual package UI; replace its contract checks with
        # the same pure function and synthetic immutable predecessor digests.
        with tempfile.TemporaryDirectory() as temporary,patch.object(deploy.shutil,'which',return_value='/fake/tool'), \
             patch.object(deploy,'STAGE19_SHA',hashlib.sha256(STAGE19.encode()).hexdigest()),patch.object(deploy,'PDF_SHA',hashlib.sha256(PDF.encode()).hexdigest()), \
             patch.object(deploy,'get',side_effect=getter),patch.object(deploy,'create',side_effect=creator),patch.object(deploy,'patch',side_effect=patcher), \
             patch.object(deploy,'secret_descriptor',side_effect=lambda name:getter('secret',name,True)), \
             patch.object(deploy,'run',side_effect=runner) as run,patch.object(deploy,'build_image'),patch.object(deploy,'probe',side_effect=probed), \
             patch.object(deploy,'drain',side_effect=drained),patch.object(deploy,'rollout'),redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            backup=Path(temporary)/'backup'
            if mode in ('success','legacy-success'): deploy.main(PACKAGE,backup)
            else:
                with self.assertRaises((RuntimeError,subprocess.CalledProcessError)): deploy.main(PACKAGE,backup)
            state=json.loads((backup/'rollback-state.json').read_text())
            self.assertEqual(backup.stat().st_mode&0o777,0o700); self.assertEqual((backup/'rollback-state.json').stat().st_mode&0o777,0o600)
            recovered=any('rollback_integrations.py' in ' '.join(call.args[0]) for call in run.call_args_list)
        return resources,before,state,creations,deletions,history,recovered

    def test_success_dry_runs_precede_mutation_and_support_scope_is_limited(self):
        resources,before,state,created,deleted,history,recovered=self.exercise('success')
        first_real=next(i for i,(operation,_) in enumerate(history) if operation=='create')
        self.assertTrue(any(op=='patch-dry' for op,_ in history[:first_real])); self.assertEqual(len(created),7)
        self.assertFalse(recovered); self.assertFalse(deleted)
        pod=resources[('deployment','aegis-core')]['spec']['template']['spec']; self.assertFalse(pod['automountServiceAccountToken'])
        core_container=next(c for c in pod['containers'] if c['name']=='core'); self.assertEqual(core_container['resources'],before[('deployment','aegis-core')]['spec']['template']['spec']['containers'][1]['resources'])
        expected=before[('configmap','kalisec-web-html')]['data']['app.js']
        for prior,current in deploy.PDF_COPY_UPDATES: expected=expected.replace(prior,current,1)
        self.assertTrue(resources[('configmap','kalisec-web-html')]['data']['app.js'].startswith(expected))

    def test_postcheck_failure_restores_core_and_retains_connection_objects(self):
        resources,before,state,created,deleted,history,recovered=self.exercise('postcheck')
        self.assertTrue(recovered); self.assertEqual(resources[('deployment','aegis-core')],before[('deployment','aegis-core')])
        self.assertEqual(resources[('configmap','kalisec-web-html')],before[('configmap','kalisec-web-html')])
        self.assertIn(('configmap',deploy.SOURCE_CONFIG),resources); self.assertIn(('secret',deploy.SOURCE_SECRET),resources)
        self.assertEqual(len(deleted),5)

    def test_drift_stops_before_new_support_resources_or_rollout(self):
        _,_,_,created,deleted,_,recovered=self.exercise('drift')
        self.assertFalse(created); self.assertFalse(deleted); self.assertFalse(recovered)

    def test_another_owner_on_identical_new_image_is_not_rolled_back(self):
        resources,_,_,_,deleted,_,recovered=self.exercise('conflict')
        self.assertTrue(recovered); self.assertFalse(deleted)
        self.assertEqual(resources[('deployment','aegis-core')]['metadata']['annotations'][deploy.MARKER],'b'*32)

    def test_legacy_account_and_optional_source_secret_complete_the_pipeline(self):
        resources,before,state,created,deleted,_,recovered=self.exercise('legacy-success')
        self.assertFalse(recovered); self.assertFalse(deleted)
        self.assertNotIn(('secret',deploy.SOURCE_SECRET),before)
        self.assertIn(('secret',deploy.SOURCE_SECRET),created)
        self.assertEqual(resources[('serviceaccount','aegis-core')],before[('serviceaccount','aegis-core')])
        self.assertEqual(state['old_pod_fields']['serviceAccountName'],{'present':True,'value':'aegis-core'})
        self.assertEqual(resources[('deployment','aegis-core')]['spec']['template']['spec']['serviceAccountName'],deploy.ACCOUNT)

    def test_identity_drift_after_build_stops_before_support_creation(self):
        for mode in ('sa-drift','secret-created-during-build'):
            with self.subTest(mode=mode):
                resources,before,_,created,deleted,history,recovered=self.exercise(mode)
                self.assertFalse(created); self.assertFalse(deleted); self.assertFalse(recovered)
                self.assertEqual(resources[('deployment','aegis-core')],before[('deployment','aegis-core')])
                self.assertNotIn(('patch',('deployment','aegis-core')),history)

    def test_identity_drift_after_support_creation_recovers_before_core_patch(self):
        for mode in ('late-sa-drift','late-secret-drift'):
            with self.subTest(mode=mode):
                resources,before,_,created,deleted,history,recovered=self.exercise(mode)
                self.assertTrue(created); self.assertTrue(recovered)
                self.assertEqual(resources[('deployment','aegis-core')],before[('deployment','aegis-core')])
                self.assertNotIn(('patch',('deployment','aegis-core')),history)
                self.assertIn(('secret',deploy.SOURCE_SECRET),resources)
                self.assertEqual(len(deleted),5)


class AppPatchTest(unittest.TestCase):
    def test_optional_pdf_is_required_and_existing_source_retained(self):
        source=('def scoped_connection(): pass\ndef tenant_context(): pass\ndef require_portal_role(): pass\ndef portal_audit(): pass\n'
            'code_explorer_repository = install_code_explorer(app)\nsource_intake_repository = install_source_intake(app)\n'
            'assessment_context_repository = install_assessment_context(app)\ninstall_report_library(app)\n')
        changed=app_patch.patched(source); self.assertTrue(changed.startswith(source)); self.assertIn('install_report_context(app)',changed)
        with self.assertRaises(ValueError): app_patch.patched(changed)
        with self.assertRaises(ValueError): app_patch.patched(source.replace('install_report_library(app)',''))


if __name__=='__main__': unittest.main()
