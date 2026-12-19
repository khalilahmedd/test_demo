"""Forward Settings upgrade with a loopback-only credential manager.

Uses an offline local image build. Owns only added pod fields, Core image,
portal overlays and UUID-marked support resources. No database migration runs.
"""
import argparse
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from decimal import Decimal

NS = 'kalisec-core'
BASE_IMAGE = 'localhost/aegis/core:stage19-private-pdf-v2'
NEW_IMAGE = 'localhost/aegis/core:stage20-integrations-v1'
NODE = 'lts-worker-02.ad.ashalholding.com'
BUILDER = 'kalil-stage20-integrations-builder'
MANAGER = 'integrations-manager'
ACCOUNT = 'kalisec-integrations-manager'
LEGACY_ACCOUNT = 'aegis-core'
POLICY = 'kalisec-integrations-policy'
SOURCE_CONFIG = 'kalisec-source-connectors'
SOURCE_SECRET = 'kalisec-source-credentials'
MARKER = 'kalisec.io/integrations-release'
MARKER_PATH = '/metadata/annotations/kalisec.io~1integrations-release'
STAGE19_MARKER = '/* KALIL_ASSESSMENT_CONTEXT_V1'
PDF_MARKER = '/* KALIL_PDF_LIBRARY_V2'
UI_MARKER = '/* KALIL_INTEGRATIONS_V1'
REPORT_MARKER = '/* KALIL_REPORT_CONTEXT_V1'
STAGE19_SHA = '6dc1304157444639169e470eef80a0eb635b249961c97b65690aa474cd7e40a4'
PDF_SHA = '1cd4c58c530987457bff25e5fc36b91df5662cc86941f137f58a7a36072f6d85'
PDF_COPY_UPDATES = (
    ('Qwen3 retrieval is not connected to this library yet.',
     'Use Report Knowledge to supply selected reviewed passages to Qwen3.'),
    ('this version does not run OCR or add report content to Qwen3.',
     'PDF intake does not run OCR or automatically send report content to Qwen3.'),
    ('This decision does not add the document to Qwen3 retrieval.',
     'After review, choose passages in Report Knowledge to supply them to Qwen3.'))
SENTINEL = 'KALISEC_INTEGRATIONS_PREFLIGHT_V1:'
POD_FIELDS = ('serviceAccountName', 'serviceAccount', 'automountServiceAccountToken')
MOUNTS = [
    {'name': 'kalisec-integrations-key', 'mountPath': '/etc/kalisec-integrations-manager', 'readOnly': True},
    {'name': 'kalisec-integrations-policy', 'mountPath': '/etc/kalisec-integrations-policy', 'readOnly': True}]
VOLUMES = [
    {'name': 'kalisec-integrations-key', 'secret': {'secretName': ACCOUNT, 'defaultMode': 292}},
    {'name': 'kalisec-integrations-policy', 'configMap': {'name': POLICY, 'defaultMode': 292}},
    {'name': 'kalisec-integrations-api', 'projected': {'defaultMode': 292, 'sources': [
        {'serviceAccountToken': {'path': 'token', 'expirationSeconds': 3600}},
        {'configMap': {'name': 'kube-root-ca.crt', 'items': [{'key': 'ca.crt', 'path': 'ca.crt'}]}},
        {'downwardAPI': {'items': [{'path': 'namespace', 'fieldRef': {'apiVersion': 'v1', 'fieldPath': 'metadata.namespace'}}]}}]}}]
RUNTIME_FILES = ('__init__.py', 'common.py', 'credential_manager.py', 'gitlab_settings.py', 'gitlab_probe.py', 'capabilities.py', 'report_context.py')
PROBE = r'''import contextlib, importlib.util, io, json, os, re, sys, tempfile
result = {'ok':False,'phase':'python'}
installed = __INSTALLED__
try:
    if sys.version_info < (3,10): raise ValueError()
    result['phase']='app_import'
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        from app import app, scoped_connection
        import ai_reasoner, pypdf
    result['phase']='database_role'
    with scoped_connection('00000000-0000-0000-0000-000000000000') as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='10000'")
            cur.execute('SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user')
            role=cur.fetchone()
            if role: result.update(effective_role=role[0],rolsuper=role[1],rolbypassrls=role[2])
            if not role or role[0]!='aegis_runtime' or role[1] or role[2]: raise ValueError()
    result['phase']='inherited_routes'
    paths={r.path for r in app.routes}
    required={'/api/source-code/uploads','/api/source-code/connectors','/api/code-explorer/snapshots',
       '/api/code-explorer/snapshots/{snapshot_id}/explain','/api/assessment-context/capabilities',
       '/api/report-library/documents','/api/report-library/search'}
    if not required<=paths or ai_reasoner.OUTPUT_CONTRACT!='fixed-operation-keys-v5' or pypdf.__version__!='7.4.1': raise ValueError()
    if not hasattr(app.state,'source_intake_repository') or not hasattr(app.state,'assessment_context_repository'): raise ValueError()
    result['inherited_routes']=True
    result['phase']='integration_presence'
    found=any(p.startswith('/api/integrations/') for p in paths)
    if installed:
        if not {'/api/integrations/capabilities','/api/integrations/gitlab','/api/report-knowledge/capabilities','/api/report-knowledge/contexts'}<=paths: raise ValueError()
        from integrations.common import load_policy, shared_key
        load_policy(); shared_key()
        if os.path.exists('/var/run/secrets/kalisec-integrations/token'): raise ValueError()
        result['core_token_absent']=True
        import urllib.request
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:8766/health/live',timeout=10) as response:
            if response.status!=200 or json.loads(response.read(1025))!={'status':'ok'}: raise ValueError()
        result['manager_health']=True
        result['phase']='manager_access'
        from integrations.gitlab_settings import ManagerClient
        manager=ManagerClient().request('/v1/gitlab')
        if manager.get('schema_version')!='kalisec.gitlab-settings.v1' or manager.get('can_manage') is not True: raise ValueError()
        result['manager_access']=True
    elif found or importlib.util.find_spec('integrations') is not None:
        raise ValueError()
    result['phase']='temporary_file'
    with tempfile.TemporaryFile() as handle:
        value=b'kalisec-integrations-preflight'; handle.write(value); handle.flush(); handle.seek(0)
        if handle.read()!=value: raise ValueError()
    result.update(tmp_ok=True,ok=True,phase='complete')
except Exception as error:
    result['class']=type(error).__name__
    code=getattr(error,'sqlstate',None) or getattr(error,'pgcode',None)
    if isinstance(code,str) and re.fullmatch('[A-Z0-9]{5}',code): result['sqlstate']=code
print('KALISEC_INTEGRATIONS_PREFLIGHT_V1:'+json.dumps(result,separators=(',',':')))
'''


def run(args, data=None, capture=False, timeout=90):
    return subprocess.run(args, input=data, check=True, timeout=timeout, stderr=subprocess.PIPE,
                          stdout=subprocess.PIPE if capture else None).stdout


def describe(error):
    if isinstance(error, subprocess.CalledProcessError): return 'command exit ' + str(error.returncode)
    if isinstance(error, RuntimeError): return str(error)
    return type(error).__name__


def get(kind, name, optional=False):
    args=['kubectl','--request-timeout=30s','-n',NS,'get',kind,name,'-o','json']
    if optional: args.append('--ignore-not-found')
    raw=run(args,capture=True,timeout=40)
    return json.loads(raw) if raw.strip() else None


def patch(kind, name, current, operations, dry=False):
    body=[{'op':'test','path':'/metadata/resourceVersion','value':current['metadata']['resourceVersion']}] + operations
    args=['kubectl','--request-timeout=30s','-n',NS,'patch',kind,name,'--type=json','--patch-file=/dev/stdin','-o','json']
    if dry: args.append('--dry-run=server')
    return json.loads(run(args,json.dumps(body).encode(),capture=True,timeout=40))


def create(document, dry=False):
    args=['kubectl','--request-timeout=30s','-n',NS,'create','-f','-','-o','json']
    if dry: args.append('--dry-run=server')
    return json.loads(run(args,json.dumps(document).encode(),capture=True,timeout=40))


def marked(current, operations, token):
    if MARKER in current['metadata'].get('annotations',{}): raise RuntimeError('An Integrations ownership marker already exists')
    result=list(operations)
    if 'annotations' not in current['metadata']: result.append({'op':'add','path':'/metadata/annotations','value':{}})
    return result+[{'op':'add','path':MARKER_PATH,'value':token}]


def base_account_name(pod):
    """Recognize the historical tokenless Core identity, not arbitrary accounts."""
    names=[pod.get(key) for key in ('serviceAccountName','serviceAccount') if pod.get(key) not in (None,'')]
    if any(not isinstance(name,str) for name in names) or len(set(names))>1:
        raise RuntimeError('Core service-account aliases disagree; no account was changed')
    name=names[0] if names else 'default'
    if name not in ('default',LEGACY_ACCOUNT):
        raise RuntimeError('Unsupported existing Core service account; only default or the reviewed aegis-core identity can be upgraded')
    if name==LEGACY_ACCOUNT and pod.get('automountServiceAccountToken') is not False:
        raise RuntimeError('The legacy aegis-core profile requires Pod token automount to remain disabled')
    return name


def validate_existing_token_layout(pod):
    # An existing projection would mint the new Pod identity after transition,
    # even when automount is false and the projection has an unrelated name.
    for volume in pod.get('volumes',[]):
        if 'csi' in volume or 'ephemeral' in volume:
            raise RuntimeError('Existing CSI or ephemeral volumes require identity review before this upgrade')
        if any('serviceAccountToken' in source for source in volume.get('projected',{}).get('sources',[])):
            raise RuntimeError('An existing service-account token projection requires identity review; no account was changed')
        downward=volume.get('downwardAPI',{}).get('items',[])
        for source in volume.get('projected',{}).get('sources',[]):
            downward=downward+source.get('downwardAPI',{}).get('items',[])
        if any(item.get('fieldRef',{}).get('fieldPath')=='spec.serviceAccountName' for item in downward):
            raise RuntimeError('An existing volume consumes the service-account identity; review is required')
    for container in pod.get('containers',[])+pod.get('initContainers',[])+pod.get('ephemeralContainers',[]):
        for item in container.get('env',[]):
            if item.get('valueFrom',{}).get('fieldRef',{}).get('fieldPath')=='spec.serviceAccountName':
                raise RuntimeError('An existing container consumes the service-account identity; review is required')


def secret_reference_requirements(pod):
    """Collect references only; credential contents are never requested here."""
    names={}
    def add(name,optional=False):
        if not isinstance(name,str) or not name:
            raise RuntimeError('An existing Secret reference is malformed')
        names[name]=names.get(name,True) and optional is True
    for volume in pod.get('volumes',[]):
        if 'secret' in volume: add(volume['secret'].get('secretName'),volume['secret'].get('optional'))
        for source in volume.get('projected',{}).get('sources',[]):
            if 'secret' in source: add(source['secret'].get('name'),source['secret'].get('optional'))
    for container in pod.get('containers',[])+pod.get('initContainers',[])+pod.get('ephemeralContainers',[]):
        for value in container.get('env',[]):
            reference=value.get('valueFrom',{}).get('secretKeyRef')
            if reference is not None: add(reference.get('name'),reference.get('optional'))
        for value in container.get('envFrom',[]):
            if 'secretRef' in value: add(value['secretRef'].get('name'),value['secretRef'].get('optional'))
    for value in pod.get('imagePullSecrets',[]): add(value.get('name'))
    return names


def secret_references(pod):
    return set(secret_reference_requirements(pod))


def secret_descriptor(name):
    # JSONPath restricts subprocess output to identity/type, never Secret data.
    output='{.metadata.uid}{"\\n"}{.metadata.resourceVersion}{"\\n"}{.type}{"\\n"}'
    raw=run(['kubectl','--request-timeout=30s','-n',NS,'get','secret',name,'--ignore-not-found','-o','jsonpath='+output],capture=True,timeout=40)
    if not raw: return None
    fields=raw.decode('utf-8','strict').splitlines()
    if len(fields)!=3 or not fields[0] or not fields[1] or not fields[2]:
        raise RuntimeError('A referenced Secret did not return its identity and type')
    return {'metadata':{'name':name,'namespace':NS,'uid':fields[0],'resourceVersion':fields[1]},'type':fields[2]}


def validate_base_identity(core,account,secrets_by_name):
    pod=core['spec']['template']['spec']; name=base_account_name(pod)
    validate_existing_token_layout(pod)
    metadata=(account or {}).get('metadata',{})
    if metadata.get('name')!=name or metadata.get('namespace')!=NS or not metadata.get('uid') or not metadata.get('resourceVersion'):
        raise RuntimeError('The existing Core service-account identity could not be verified')
    annotations=metadata.get('annotations',{})
    if set(annotations)-{'kubectl.kubernetes.io/last-applied-configuration'}:
        raise RuntimeError('Existing service-account annotations require workload-identity review; they were preserved')
    if any(key!='app' and not key.startswith('app.kubernetes.io/') for key in metadata.get('labels',{})):
        raise RuntimeError('Existing service-account labels require workload-identity review; they were preserved')
    template_metadata=core['spec']['template'].get('metadata',{})
    if any(key!='kubectl.kubernetes.io/restartedAt' and not key.startswith('kalisec.io/') for key in template_metadata.get('annotations',{})):
        raise RuntimeError('Existing Pod template annotations require workload-identity review; they were preserved')
    if any(key!='app' and not key.startswith(('app.kubernetes.io/','kalisec.io/')) for key in template_metadata.get('labels',{})):
        raise RuntimeError('Existing Pod template labels require workload-identity review; they were preserved')
    if account.get('imagePullSecrets') and not pod.get('imagePullSecrets'):
        raise RuntimeError('Core inherits image-pull secrets from its current account; this configuration requires review before transition')
    if name==LEGACY_ACCOUNT:
        if account.get('automountServiceAccountToken') is not False:
            raise RuntimeError('The historical aegis-core ServiceAccount must retain token automount disabled')
        if len(pod.get('containers',[]))!=1 or pod.get('initContainers') or pod.get('ephemeralContainers'):
            raise RuntimeError('Additional containers on the legacy aegis-core identity require review before transition')
    references=secret_reference_requirements(pod)
    if set(secrets_by_name)!=set(references): raise RuntimeError('Referenced Secret metadata is incomplete')
    for secret_name in references:
        descriptor=secrets_by_name[secret_name]
        if descriptor is None:
            if references[secret_name]: continue
            raise RuntimeError('A required existing Secret is unavailable; no identity transition was attempted')
        meta=descriptor.get('metadata',{})
        if meta.get('name')!=secret_name or meta.get('namespace')!=NS or not meta.get('uid') or not meta.get('resourceVersion'):
            raise RuntimeError('Referenced Secret identity could not be verified')
        if not isinstance(descriptor.get('type'),str) or not descriptor['type']:
            raise RuntimeError('Referenced Secret type could not be verified')
        if descriptor.get('type')=='kubernetes.io/service-account-token':
            raise RuntimeError('An existing service-account token Secret is consumed by Core; identity review is required')


def identity_snapshot(core):
    pod=core['spec']['template']['spec']; name=base_account_name(pod)
    account=get('serviceaccount',name)
    descriptors={name:secret_descriptor(name) for name in sorted(secret_references(pod))}
    validate_base_identity(core,account,descriptors)
    return {'account':{'name':name,'uid':account['metadata']['uid'],'resourceVersion':account['metadata']['resourceVersion']},
            'secrets':{name:({'uid':value['metadata']['uid'],'resourceVersion':value['metadata']['resourceVersion'],'type':value['type']}
                            if value is not None else {'absent':True})
                       for name,value in descriptors.items()}}


def validate_core(core, expected=BASE_IMAGE):
    pod=core['spec']['template']['spec']
    matches=[(i,c) for i,c in enumerate(pod['containers']) if c['name']=='core']
    if len(matches)!=1 or matches[0][1]['image']!=expected:
        raise RuntimeError('Stage20 requires the exact Stage19 private-PDF-v2 Core image; use the packaged prerequisite first')
    index, container=matches[0]
    if core['spec'].get('replicas',1)!=1 or pod.get('nodeSelector',{}).get('kubernetes.io/hostname')!=NODE:
        raise RuntimeError('The existing single Core replica on Worker02 is required')
    if container.get('imagePullPolicy')=='Always' or container.get('securityContext',{}).get('readOnlyRootFilesystem') is not True:
        raise RuntimeError('Existing local-image policy and read-only Core root filesystem are required')
    if pod.get('hostPID') or pod.get('hostNetwork') or pod.get('shareProcessNamespace'):
        raise RuntimeError('Separate container process namespaces are required for the manager token')
    if expected==BASE_IMAGE:
        name=base_account_name(pod)
        validate_existing_token_layout(pod)
        if name==LEGACY_ACCOUNT and (len(pod.get('containers',[]))!=1 or pod.get('initContainers') or pod.get('ephemeralContainers')):
            raise RuntimeError('Additional containers on the legacy aegis-core identity require review before transition')
    args=container.get('command',[])+container.get('args',[])
    for i,arg in enumerate(args):
        if (arg.startswith('--workers=') and arg!='--workers=1') or (arg=='--workers' and (i+1==len(args) or args[i+1]!='1')):
            raise RuntimeError('Only one Core process is supported')
    for value in container.get('env',[]):
        if value.get('name') in ('WEB_CONCURRENCY','UVICORN_WORKERS') and value.get('value')!='1':
            raise RuntimeError('Only one Core process is supported')
    resources=container.get('resources',{})
    request=quantity_bytes(resources.get('requests',{}).get('memory'))
    limit=quantity_bytes(resources.get('limits',{}).get('memory'))
    if request<512*1024**2 or limit<max(request,2*1024**3):
        raise RuntimeError('Existing Core memory request of at least 512Mi and limit of at least 2Gi are required')
    return index


def quantity_bytes(value):
    match=re.fullmatch(r'([+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)([KMGTPE]i|[numkKMGTPE]?)',str(value))
    if not match: raise RuntimeError('Unsupported or missing Core memory quantity')
    amount,suffix=match.groups()
    scales={'':1,'n':Decimal('0.000000001'),'u':Decimal('0.000001'),'m':Decimal('0.001'),'k':1000,'K':1000,
        **{x:1000**i for i,x in enumerate('MGTPE',2)},**{x+'i':1024**i for i,x in enumerate('KMGTPE',1)}}
    return Decimal(amount)*scales[suffix]


def manager_spec():
    health="import json,urllib.request; o=urllib.request.build_opener(urllib.request.ProxyHandler({})); r=o.open('http://127.0.0.1:8766/health/live',timeout=3); assert r.status==200 and json.load(r)=={'status':'ok'}"
    return {'name':MANAGER,'image':NEW_IMAGE,'imagePullPolicy':'Never','workingDir':'/app',
        'command':['python','-m','integrations.credential_manager'],
        'securityContext':{'runAsNonRoot':True,'runAsUser':999,'runAsGroup':999,'readOnlyRootFilesystem':True,
            'allowPrivilegeEscalation':False,'capabilities':{'drop':['ALL']},'seccompProfile':{'type':'RuntimeDefault'}},
        'resources':{'requests':{'cpu':'25m','memory':'32Mi'},'limits':{'cpu':'500m','memory':'128Mi'}},
        'volumeMounts':MOUNTS+[{'name':'kalisec-integrations-api','mountPath':'/var/run/secrets/kalisec-integrations','readOnly':True}],
        'readinessProbe':{'exec':{'command':['python','-c',health]},'periodSeconds':10,'timeoutSeconds':5,'failureThreshold':3},
        'livenessProbe':{'exec':{'command':['python','-c',health]},'periodSeconds':20,'timeoutSeconds':5,'failureThreshold':3},
        'startupProbe':{'exec':{'command':['python','-c',health]},'periodSeconds':5,'timeoutSeconds':5,'failureThreshold':24}}


def deployment_operations(core, token):
    index=validate_core(core); pod=core['spec']['template']['spec']; container=pod['containers'][index]
    names={v['name'] for v in VOLUMES}
    if any(c.get('name')==MANAGER for c in pod['containers']): raise RuntimeError('An integration-manager container already exists')
    if any(v.get('name') in names for v in pod.get('volumes',[])): raise RuntimeError('An integration volume name is already in use')
    targets=[m['mountPath'] for m in MOUNTS]+['/var/run/secrets/kalisec-integrations']
    for c in pod.get('containers',[])+pod.get('initContainers',[])+pod.get('ephemeralContainers',[]):
        for mount in c.get('volumeMounts',[]):
            path=mount.get('mountPath','').rstrip('/') or '/'
            if mount.get('name') in names or (c['name']=='core' and any(t==path or t.startswith(path.rstrip('/')+'/') or path.startswith(t+'/') for t in targets)):
                raise RuntimeError('An integration mount conflicts with existing container configuration')
    base=f'/spec/template/spec/containers/{index}'
    ops=[{'op':'test','path':base+'/name','value':'core'}, {'op':'test','path':base+'/image','value':BASE_IMAGE},
         {'op':'replace','path':base+'/image','value':NEW_IMAGE}]
    for root, field, existing, additions in ((base,'volumeMounts',container,MOUNTS),('/spec/template/spec','volumes',pod,VOLUMES)):
        if field not in existing: ops.append({'op':'add','path':root+'/'+field,'value':[]})
        ops.extend({'op':'add','path':root+'/'+field+'/-','value':value} for value in additions)
    ops.append({'op':'add','path':'/spec/template/spec/containers/-','value':manager_spec()})
    for key,value in (('serviceAccountName',ACCOUNT),('serviceAccount',ACCOUNT),('automountServiceAccountToken',False)):
        ops.append({'op':'add','path':'/spec/template/spec/'+key,'value':value})
    return marked(core,ops,token)


def review_preview(original, preview, token):
    """Allow Kubernetes defaults on the new manager; reject unrelated mutation."""
    if preview['metadata']['uid']!=original['metadata']['uid'] or preview['metadata'].get('annotations',{}).get(MARKER)!=token:
        raise RuntimeError('The server preview did not preserve deployment identity and ownership')
    template=json.loads(json.dumps(preview['spec']['template'])); pod=template['spec']
    managers=[c for c in pod['containers'] if c.get('name')==MANAGER]
    cores=[c for c in pod['containers'] if c.get('name')=='core']
    if len(managers)!=1 or len(cores)!=1: raise RuntimeError('The server preview changed the expected container identities')
    manager=managers[0]; normalized=json.loads(json.dumps(manager))
    for key,default in (('terminationMessagePath','/dev/termination-log'),('terminationMessagePolicy','File')):
        if key in normalized and normalized.pop(key)!=default: raise RuntimeError('The server preview changed manager defaults')
    for probe_name in ('readinessProbe','livenessProbe','startupProbe'):
        for key,default in (('successThreshold',1),('initialDelaySeconds',0)):
            if key in normalized.get(probe_name,{}) and normalized[probe_name].pop(key)!=default:
                raise RuntimeError('The server preview changed manager probe defaults')
    if normalized!=manager_spec(): raise RuntimeError('The server preview changed the reviewed manager contract')
    if cores[0]['image']!=NEW_IMAGE: raise RuntimeError('The server preview changed the new Core image')
    cores[0]['image']=BASE_IMAGE
    prior=original['spec']['template']['spec']; prior_core=next(c for c in prior['containers'] if c.get('name')=='core')
    for target,field,owned,old in ((cores[0],'volumeMounts',MOUNTS,prior_core),(pod,'volumes',VOLUMES,prior)):
        names={item['name'] for item in owned}; selected=[v for v in target.get(field,[]) if v.get('name') in names]
        if len(selected)!=len(owned) or any(sum(v==item for v in selected)!=1 for item in owned):
            raise RuntimeError('The server preview changed an integration mount or volume')
        target[field]=[v for v in target[field] if v.get('name') not in names]
        if field not in old and not target[field]: target.pop(field)
    pod['containers'].remove(manager)
    for key,value in (('serviceAccountName',ACCOUNT),('serviceAccount',ACCOUNT),('automountServiceAccountToken',False)):
        if key not in pod or pod[key]!=value: raise RuntimeError('The server preview changed manager service-account isolation')
        if key in prior: pod[key]=prior[key]
        else: pod.pop(key)
    if template!=original['spec']['template']:
        raise RuntimeError('The server preview changed unrelated Core configuration; nothing was applied')


def common_module(package):
    spec=importlib.util.spec_from_file_location('kalisec_deploy_integrations_common',package/'integrations/common.py')
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def initial_policy(common, config, existing, origins):
    if existing is not None:
        with tempfile.TemporaryDirectory(prefix='kalisec-policy-check-') as temporary:
            path=Path(temporary)/'policy.json'; path.write_text(existing.get('data',{}).get('policy.json',''))
            value=common.load_policy(str(path))
        if origins and any(common.origin(o) not in {v['base_url'] for v in value['origins']} for o in origins):
            raise RuntimeError('The existing server policy was preserved; add another server in Settings after rollout')
        return value
    bases={common.origin(o) for o in origins}
    raw=(config or {}).get('data',{}).get('connectors.json','')
    if raw.strip():
        value=common.parse_json(raw.encode())
        if not isinstance(value,dict) or set(value)!={'schema_version','connectors'} or value['schema_version']!='kalisec.sources.v1' or not isinstance(value['connectors'],list) or len(value['connectors'])>50:
            raise RuntimeError('Existing source connector configuration is invalid')
        for connector in value['connectors']:
            if not isinstance(connector,dict) or 'base_url' not in connector: raise RuntimeError('Existing source connector configuration is invalid')
            bases.add(common.origin(connector['base_url']))
    if len(bases)>20: raise RuntimeError('More than twenty GitLab server origins require a reviewed policy change')
    return {'schema_version':'kalisec.integrations-policy.v1','origins':[
        {'id':'gitlab-'+hashlib.sha256(base.encode()).hexdigest()[:12],'label':base.removeprefix('https://')[:160],'base_url':base}
        for base in sorted(bases)]}


def resource(kind,name,token,**fields):
    group='rbac.authorization.k8s.io/v1' if kind in ('Role','RoleBinding') else 'v1'
    return {'apiVersion':group,'kind':kind,'metadata':{'name':name,'namespace':NS,'annotations':{MARKER:token}},**fields}


def support_plan(token, config, credentials, policy_resource, policy):
    result=[]
    if config is None:
        result.append((resource('ConfigMap',SOURCE_CONFIG,token,data={'connectors.json':json.dumps({'schema_version':'kalisec.sources.v1','connectors':[]})}),True))
    if credentials is None: result.append((resource('Secret',SOURCE_SECRET,token,type='Opaque',data={}),True))
    if policy_resource is None: result.append((resource('ConfigMap',POLICY,token,data={'policy.json':json.dumps(policy)}),False))
    result.extend([
        (resource('Secret',ACCOUNT,token,type='Opaque',data={'key':base64.b64encode(secrets.token_urlsafe(32).encode()).decode()}),False),
        (resource('ServiceAccount',ACCOUNT,token,automountServiceAccountToken=False),False),
        (resource('Role',ACCOUNT,token,rules=[
            {'apiGroups':[''],'resources':['configmaps'],'resourceNames':[SOURCE_CONFIG,POLICY],'verbs':['get','patch']},
            {'apiGroups':[''],'resources':['secrets'],'resourceNames':[SOURCE_SECRET],'verbs':['get','patch']}]),False),
        (resource('RoleBinding',ACCOUNT,token,roleRef={'apiGroup':'rbac.authorization.k8s.io','kind':'Role','name':ACCOUNT},
            subjects=[{'kind':'ServiceAccount','name':ACCOUNT,'namespace':NS}]),False)])
    return result


def signature(value):
    result=json.loads(json.dumps(value)); metadata=result['metadata']
    for field in ('uid','resourceVersion','creationTimestamp','managedFields','generation','selfLink'): metadata.pop(field,None)
    result.pop('status',None)
    return hashlib.sha256(json.dumps(result,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def web_with_overlay(web, overlay):
    old=web.get('data',{}).get('app.js','')
    if MARKER in web['metadata'].get('annotations',{}): raise RuntimeError('An Integrations portal ownership marker already exists')
    if not all(s in old for s in ('function renderSettings(','function api(','X-Kalisec-Request','function route(')):
        raise RuntimeError('The expected Settings, navigation and authentication helpers are missing')
    for marker in ('/* KALIL_CODE_EXPLORER_V1','/* KALIL_SOURCE_INTAKE_V1',STAGE19_MARKER,PDF_MARKER):
        if old.count(marker)!=1: raise RuntimeError('The Stage19 source, evidence and PDF overlays must each appear exactly once')
    first,second=old.index(STAGE19_MARKER),old.index(PDF_MARKER)
    if first>=second or hashlib.sha256(old[first:second].strip().encode()).hexdigest()!=STAGE19_SHA or hashlib.sha256(old[second:].strip().encode()).hexdigest()!=PDF_SHA:
        raise RuntimeError('The installed Stage19 and PDF portal overlays differ from the reviewed release')
    if any(marker in old or overlay.count(marker)!=1 for marker in (UI_MARKER,REPORT_MARKER)):
        raise RuntimeError('Settings or Report Knowledge overlay is already present or invalid')
    updated=old
    for prior,current in PDF_COPY_UPDATES:
        if old.count(prior)!=1: raise RuntimeError('The reviewed PDF intake wording is missing or duplicated')
        updated=updated.replace(prior,current,1)
    new=updated+'\n\n'+overlay+'\n'
    size=sum(len(k.encode())+len(v.encode()) for k,v in web.get('data',{}).items())
    size+=sum(len(k.encode())+len(base64.b64decode(v,validate=True)) for k,v in web.get('binaryData',{}).items())
    if size+len(new.encode())-len(old.encode())>850000: raise RuntimeError('Portal ConfigMap data would exceed the installer budget')
    return old,new


def probe(installed=False):
    raw=run(['kubectl','--request-timeout=180s','-n',NS,'exec','-i','deployment/aegis-core','-c','core','--','python','-'],
        PROBE.replace('__INSTALLED__',repr(installed)).encode(),capture=True,timeout=190)
    lines=raw.decode('utf-8','replace').splitlines()
    if not lines or not lines[-1].startswith(SENTINEL): raise RuntimeError('Core probe did not return its structured status')
    value=json.loads(lines[-1][len(SENTINEL):])
    if not isinstance(value,dict) or type(value.get('ok')) is not bool: raise RuntimeError('Core probe returned invalid status')
    keys=('ok','phase','class','sqlstate','effective_role','rolsuper','rolbypassrls','inherited_routes','core_token_absent','manager_health','manager_access','tmp_ok')
    print('Core check: '+json.dumps({k:value[k] for k in keys if k in value},separators=(',',':')),flush=True)
    if not value['ok']: raise RuntimeError('Core prerequisites failed; review the structured phase above')


def rollout(name):
    run(['kubectl','-n',NS,'rollout','status','deployment/'+name,'--timeout=300s'],timeout=330)


def drain(integration):
    run(['kubectl','--request-timeout=17m','-n',NS,'exec','-i','deployment/aegis-core','-c','core','--','python','-u','-'],
        (integration/'wait_for_work.py').read_bytes(),timeout=1030)


def write_private(path, value):
    with path.open('x',encoding='utf-8') as handle: handle.write(value)
    path.chmod(0o600)


def save_state(backup,state):
    write_private(backup/'rollback-state.pending.json',json.dumps(state,indent=2))
    (backup/'rollback-state.pending.json').replace(backup/'rollback-state.json')


def backup_state(backup,integration,core,web,old,new,token):
    backup.mkdir(parents=True,exist_ok=False,mode=0o700)
    pod=core['spec']['template']['spec']; container=pod['containers'][validate_core(core)]
    state={'old_image':BASE_IMAGE,'new_image':NEW_IMAGE,'release_uuid':token,'core_uid':core['metadata']['uid'],'web_uid':web['metadata']['uid'],
        'old_web_sha256':hashlib.sha256(old.encode()).hexdigest(),'new_web_sha256':hashlib.sha256(new.encode()).hexdigest(),
        'old_pod_fields':{k:{'present':k in pod,'value':pod.get(k)} for k in POD_FIELDS},
        'had_volumes':'volumes' in pod,'had_core_mounts':'volumeMounts' in container,'created_resources':[]}
    for name,value in (('core.json',core),('web.json',web),('rollback-state.json',state)): write_private(backup/name,json.dumps(value,indent=2))
    write_private(backup/'app.js',old)
    for name in ('rollback_integrations.py','wait_for_work.py'): write_private(backup/name,(integration/name).read_text())
    write_private(backup/'ROLLBACK.sh','#!/usr/bin/env bash\nset -euo pipefail\nTASK_BACKUP_DIR=$(cd -- "$(dirname -- "$0")" && pwd)\nexec python3 "$TASK_BACKUP_DIR/rollback_integrations.py" "$TASK_BACKUP_DIR"\n')
    (backup/'ROLLBACK.sh').chmod(0o700)
    return state


def builder_manifest(token):
    return {'apiVersion':'v1','kind':'Pod','metadata':{'name':BUILDER,'namespace':NS,'labels':{'app':'aegis-image-builder'},'annotations':{MARKER:token}},'spec':{
        'restartPolicy':'Never','nodeSelector':{'kubernetes.io/hostname':NODE},'automountServiceAccountToken':False,
        'containers':[{'name':'dind','image':'docker:27-dind','imagePullPolicy':'Never',
            'args':['--storage-driver=vfs','--host=unix:///var/run/docker.sock','--tls=false'],'securityContext':{'privileged':True},
            'resources':{'requests':{'cpu':'500m','memory':'1Gi'},'limits':{'cpu':'4','memory':'4Gi'}},
            'volumeMounts':[{'name':'host-containerd','mountPath':'/host-containerd.sock'}]}],
        'volumes':[{'name':'host-containerd','hostPath':{'path':'/run/k3s/containerd/containerd.sock','type':'Socket'}}]}}


def cleanup_builder(token, uid):
    current=get('pod',BUILDER,True)
    if current is None: return
    metadata=current['metadata']
    if metadata.get('annotations',{}).get(MARKER)!=token or (uid is not None and metadata['uid']!=uid):
        raise RuntimeError('A replacement builder pod was retained')
    options={'apiVersion':'v1','kind':'DeleteOptions','propagationPolicy':'Background',
        'preconditions':{'uid':metadata['uid'],'resourceVersion':metadata['resourceVersion']}}
    run(['kubectl','--request-timeout=20s','delete','--raw','/api/v1/namespaces/'+NS+'/pods/'+BUILDER,'-f','-'],
        json.dumps(options).encode(),capture=True,timeout=30)


def build_image(package,integration,backup):
    attempted=False; token=uuid.uuid4().hex; uid=None
    try:
        with tempfile.TemporaryDirectory(prefix='build-',dir=backup) as temporary:
            build=Path(temporary); (build/'integrations').mkdir(); (build/'assessment_context').mkdir()
            for name in RUNTIME_FILES: shutil.copyfile(package/'integrations'/name,build/'integrations'/name)
            for name in ('evidence.py','evidence_qwen.py'): shutil.copyfile(package/'context_bridge'/name,build/'assessment_context'/name)
            for name in ('patch_app.py','smoke_integrations.py'): shutil.copyfile(integration/name,build/name)
            (build/'Dockerfile').write_text(f'''FROM {BASE_IMAGE}
USER 0:0
COPY --chown=999:999 integrations/ /app/integrations/
COPY --chown=999:999 assessment_context/ /app/assessment_context/
COPY --chown=999:999 patch_app.py smoke_integrations.py /app/
RUN python /app/patch_app.py && python -m compileall -q /app/integrations /app/assessment_context /app/app.py && rm /app/patch_app.py
USER 999:999
''')
            attempted=True; created=create(builder_manifest(token)); uid=created['metadata']['uid']
            run(['kubectl','-n',NS,'wait','--for=condition=Ready','pod/'+BUILDER,'--timeout=240s'],timeout=270)
            prefix=['kubectl','--request-timeout=10m','-n',NS,'exec',BUILDER,'-c','dind','--']
            for _ in range(40):
                try: run(prefix+['docker','info'],capture=True,timeout=15); break
                except (subprocess.CalledProcessError,subprocess.TimeoutExpired): time.sleep(3)
            else: raise RuntimeError('Docker builder did not become ready')
            run(prefix+['ctr','--address','/host-containerd.sock','-n','k8s.io','images','export','/tmp/base.tar',BASE_IMAGE],timeout=630)
            run(prefix+['docker','load','-i','/tmp/base.tar'],timeout=630)
            run(prefix+['mkdir','-p','/workspace'])
            for path in build.iterdir(): run(['kubectl','-n',NS,'cp','-c','dind',str(path),BUILDER+':/workspace/'+path.name],timeout=120)
            run(['kubectl','--request-timeout=30m','-n',NS,'exec',BUILDER,'-c','dind','--','docker','build','--network=none','--pull=false','-t',NEW_IMAGE,'/workspace'],timeout=1830)
            run(prefix+['docker','run','--rm','--network=none','--entrypoint','python',NEW_IMAGE,'/app/smoke_integrations.py'],timeout=180)
            run(prefix+['docker','save','-o','/tmp/integrations.tar',NEW_IMAGE],timeout=630)
            run(prefix+['ctr','--address','/host-containerd.sock','-n','k8s.io','images','import','/tmp/integrations.tar'],timeout=630)
    finally:
        if attempted:
            try: cleanup_builder(token,uid)
            except Exception: print('Temporary integration builder cleanup requires review.',file=sys.stderr)


def main(package=None,backup=None,origins=()):
    if package is None:
        parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('package'); parser.add_argument('backup')
        parser.add_argument('--gitlab-origin',action='append',default=[])
        args=parser.parse_args(); package,backup,origins=args.package,args.backup,args.gitlab_origin
    package,backup=Path(package).resolve(),Path(backup).resolve(); integration=package/'integration'
    for command in ('kubectl','python3'):
        if not shutil.which(command): raise RuntimeError('Missing command: '+command)
    original=get('deployment','aegis-core'); validate_core(original)
    prior_identity=identity_snapshot(original)
    print('Existing Core identity verified: '+prior_identity['account']['name']+'; original account and bindings will be retained.',flush=True)
    token=uuid.uuid4().hex; deployment_operations(original,token)
    for name in ('aegis-core','kalisec-web'): rollout(name)
    web=get('configmap','kalisec-web-html')
    overlay=(package/'integrations/integrations.js').read_text()+'\n\n'+(package/'integrations/report_context.js').read_text()
    old,new=web_with_overlay(web,overlay)
    config=get('configmap',SOURCE_CONFIG,True); credentials=get('secret',SOURCE_SECRET,True); policy_resource=get('configmap',POLICY,True)
    if credentials is not None and credentials.get('type','Opaque')!='Opaque': raise RuntimeError('Existing source credentials have an unexpected Secret type')
    common=common_module(package); policy=initial_policy(common,config,policy_resource,origins)
    for kind in ('secret','serviceaccount','role','rolebinding'):
        if get(kind,ACCOUNT,True) is not None: raise RuntimeError('An integration-manager support resource already exists; inspect it before retrying')
    if not get('configmap','kube-root-ca.crt').get('data',{}).get('ca.crt'): raise RuntimeError('The namespace Kubernetes CA bundle is unavailable')
    if run(['kubectl','-n',NS,'get','pod',BUILDER,'--ignore-not-found','-o','name'],capture=True).strip(): raise RuntimeError('The integration builder pod already exists')
    probe()
    state=backup_state(backup,integration,original,web,old,new,token)
    state['prior_identity']=prior_identity; save_state(backup,state)
    print('Private backup and rollback: '+str(backup/'ROLLBACK.sh'),flush=True)
    changes_started=False
    try:
        print('Building Settings and private PDF-reference support offline...',flush=True)
        build_image(package,integration,backup)
        print('Pause new planner, source, evidence and PDF work until rollout finishes.',flush=True); drain(integration)
        core=get('deployment','aegis-core'); validate_core(core)
        if core['metadata']['uid']!=state['core_uid'] or core['spec']['template']!=original['spec']['template']: raise RuntimeError('Core configuration changed during the build')
        if identity_snapshot(core)!=prior_identity: raise RuntimeError('Existing account or referenced Secret identity changed during the build; no rollout attempted')
        current_web=get('configmap','kalisec-web-html')
        if current_web['metadata']['uid']!=state['web_uid'] or current_web.get('data',{}).get('app.js')!=old: raise RuntimeError('Portal content changed during the build')
        for kind,name,prior in (('configmap',SOURCE_CONFIG,config),('secret',SOURCE_SECRET,credentials),('configmap',POLICY,policy_resource)):
            current=get(kind,name,True)
            if (current is None)!=(prior is None) or (current is not None and current['metadata']['resourceVersion']!=prior['metadata']['resourceVersion']):
                raise RuntimeError('Connection configuration changed during the build; it was preserved')
        probe()
        documents=support_plan(token,config,credentials,policy_resource,policy)
        previews=[(create(document,dry=True),retain) for document,retain in documents]
        preview=patch('deployment','aegis-core',core,deployment_operations(core,token),dry=True)
        review_preview(core,preview,token)
        patch('configmap','kalisec-web-html',current_web,marked(current_web,[{'op':'test','path':'/data/app.js','value':old},{'op':'replace','path':'/data/app.js','value':new}],token),dry=True)
        pod=preview['spec']['template']['spec']; index=next(i for i,c in enumerate(pod['containers']) if c['name']=='core')
        state.update(new_template=preview['spec']['template'],manager=next(c for c in pod['containers'] if c['name']==MANAGER),
            volumes=[v for v in pod['volumes'] if v['name'] in {x['name'] for x in VOLUMES}],
            core_mounts=[m for m in pod['containers'][index]['volumeMounts'] if m['name'] in {x['name'] for x in MOUNTS}])
        save_state(backup,state)
        expected_identity=json.loads(json.dumps(prior_identity))
        for (document,retain),(normalized,_) in zip(documents,previews):
            entry={'kind':document['kind'],'name':document['metadata']['name'],'uid':None,'signature':signature(normalized),'retain':retain}
            state['created_resources'].append(entry); save_state(backup,state); changes_started=True
            created=create(document); entry.update(uid=created['metadata']['uid'],signature=signature(created)); save_state(backup,state)
            if (document['kind']=='Secret' and document['metadata']['name']==SOURCE_SECRET
                    and expected_identity['secrets'].get(SOURCE_SECRET)=={'absent':True}):
                expected_identity['secrets'][SOURCE_SECRET]={'uid':created['metadata']['uid'],
                    'resourceVersion':created['metadata']['resourceVersion'],'type':created['type']}
        core=get('deployment','aegis-core')
        if core['metadata']['uid']!=state['core_uid'] or core['spec']['template']!=original['spec']['template']: raise RuntimeError('Core configuration changed before the rollout')
        if identity_snapshot(core)!=expected_identity: raise RuntimeError('Existing account or referenced Secret identity changed before rollout; original configuration was retained')
        patch('deployment','aegis-core',core,deployment_operations(core,token)); rollout('aegis-core')
        current=get('deployment','aegis-core'); validate_core(current,NEW_IMAGE)
        if current['metadata']['uid']!=state['core_uid'] or current['metadata'].get('annotations',{}).get(MARKER)!=token or current['spec']['template']!=state['new_template']:
            raise RuntimeError('The installed Core manager configuration differs from its reviewed ownership state')
        probe(True)
        current_web=get('configmap','kalisec-web-html')
        if current_web['metadata']['uid']!=state['web_uid'] or current_web.get('data',{}).get('app.js')!=old: raise RuntimeError('Portal content changed during rollout')
        web_with_overlay(current_web,overlay)
        patch('configmap','kalisec-web-html',current_web,marked(current_web,[{'op':'test','path':'/data/app.js','value':old},{'op':'replace','path':'/data/app.js','value':new}],token))
        run(['kubectl','-n',NS,'rollout','restart','deployment/kalisec-web']); rollout('kalisec-web')
        current_web=get('configmap','kalisec-web-html')
        if current_web['metadata']['uid']!=state['web_uid'] or current_web['metadata'].get('annotations',{}).get(MARKER)!=token or hashlib.sha256(current_web.get('data',{}).get('app.js','').encode()).hexdigest()!=state['new_web_sha256']:
            raise RuntimeError('Portal ownership or content changed during rollout')
        changes_started=False
        print('Settings integrations deployed. Existing source, evidence, private PDF and Qwen capabilities were retained.')
        print('Open Settings and run the documented fictional and approved-connection acceptance checks.')
        print('Rollback: '+str(backup/'ROLLBACK.sh'))
    except BaseException:
        if changes_started:
            print('Deployment interrupted; restoring owned application and support resources.',file=sys.stderr)
            try: run([sys.executable,str(backup/'rollback_integrations.py'),str(backup),'--recovery'],timeout=1200)
            except Exception: print('Automatic recovery requires review: '+str(backup/'ROLLBACK.sh'),file=sys.stderr)
        raise


if __name__=='__main__':
    os.umask(0o077); signal.signal(signal.SIGTERM,lambda *_:(_ for _ in ()).throw(KeyboardInterrupt()))
    try: main()
    except (Exception,KeyboardInterrupt) as error:
        print('Integrations deployment stopped: '+describe(error),file=sys.stderr); sys.exit(1)
