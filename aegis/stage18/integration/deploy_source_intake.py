"""Deploy Source Code Intake on the Stage17 Code Explorer image.

Uses the existing local-image builder pattern. No private source trees are used by
build checks. No command removes evidence data or changes PostgreSQL storage.
"""
import hashlib
import json
import os
import pathlib
import re
import signal
import shutil
import subprocess
import sys
import time
import urllib.request
from decimal import Decimal

NS = 'kalisec-core'
DATA_NS = 'kalisec-data'
ALLOWED_IMAGES = {'localhost/aegis/core:stage17-code-explorer-v1'}
NEW_IMAGE = 'localhost/aegis/core:stage18-source-intake-v1'
BUILDER = 'kalil-source-intake-v1-builder'
NODE = 'lts-worker-02.ad.ashalholding.com'
ANNOTATION = 'nginx.ingress.kubernetes.io/proxy-body-size'
BODY_SIZE = '16m'
SOURCE_VOLUMES = [
    {'name':'kalisec-source-config','configMap':{'name':'kalisec-source-connectors','optional':True}},
    {'name':'kalisec-source-secrets','secret':{'secretName':'kalisec-source-credentials','optional':True,'defaultMode':292}},
]
SOURCE_MOUNTS = [
    {'name':'kalisec-source-config','mountPath':'/etc/kalisec-source','readOnly':True},
    {'name':'kalisec-source-secrets','mountPath':'/etc/kalisec-source-secrets','readOnly':True},
]

def add_source_mounts(core, index):
    pod = core['spec']['template']['spec']
    container = pod['containers'][index]
    names = {item['name'] for item in SOURCE_VOLUMES}
    if any(item.get('name') in names for item in pod.get('volumes', [])):
        raise RuntimeError('Source volume names already exist; no independent configuration was overwritten.')
    if any(item.get('name') in names or item.get('mountPath') in {m['mountPath'] for m in SOURCE_MOUNTS}
           for item in container.get('volumeMounts', [])):
        raise RuntimeError('Source mount paths already exist; no independent configuration was overwritten.')
    operations=[]
    for parent, field, current, additions in (
        ('/spec/template/spec','volumes',pod,SOURCE_VOLUMES),
        (f'/spec/template/spec/containers/{index}','volumeMounts',container,SOURCE_MOUNTS)):
        path=parent+'/'+field
        if field not in current:
            operations.append({'op':'add','path':path,'value':additions})
        else:
            operations.extend({'op':'add','path':path+'/-','value':item} for item in additions)
    return operations

def quantity_bytes(value):
    if value is None:
        return Decimal(0)
    match=re.fullmatch(r'([+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)([KMGTPE]i|[numkKMGTPE]?)',str(value))
    if not match:
        raise RuntimeError('Unsupported Kubernetes memory quantity; no rollout attempted.')
    amount, suffix=match.groups()
    scales={'':1,'n':Decimal('0.000000001'),'u':Decimal('0.000001'),'m':Decimal('0.001'),
            'k':1000,'K':1000,'M':1000**2,'G':1000**3,'T':1000**4,'P':1000**5,'E':1000**6,
            'Ki':1024,'Mi':1024**2,'Gi':1024**3,'Ti':1024**4,'Pi':1024**5,'Ei':1024**6}
    return Decimal(amount)*scales[suffix]

def memory_plan(container):
    resources=container.get('resources',{})
    old_request=resources.get('requests',{}).get('memory')
    old_limit=resources.get('limits',{}).get('memory')
    new_request=old_request if quantity_bytes(old_request)>=512*1024**2 else '512Mi'
    minimum=max(Decimal(2*1024**3),quantity_bytes(new_request))
    new_limit=old_limit if quantity_bytes(old_limit)>=minimum else (
        new_request if quantity_bytes(new_request)>2*1024**3 else '2Gi')
    return {'old_memory_limits_value':old_limit,'new_memory_limits_value':new_limit,
            'old_memory_requests_value':old_request,'new_memory_requests_value':new_request,
            'memory_changed':old_limit!=new_limit or old_request!=new_request}

def add_memory_patch(container,index,state):
    resources=container.get('resources',{})
    for section in ('limits','requests'):
        if resources.get(section,{}).get('memory')!=state['old_memory_'+section+'_value']:
            raise RuntimeError('Core memory configuration changed during the build.')
    if not state['memory_changed']:
        return []
    prefix=f'/spec/template/spec/containers/{index}/resources'
    ops=[]
    if 'resources' not in container:
        ops.append({'op':'add','path':prefix,'value':{}})
    for section in ('limits','requests'):
        if section not in resources:
            ops.append({'op':'add','path':prefix+'/'+section,'value':{}})
        ops.append({'op':'add','path':prefix+'/'+section+'/memory',
                    'value':state['new_memory_'+section+'_value']})
    return ops

def run(args, data=None, capture=False, timeout=None):
    return subprocess.run(args, input=data, check=True, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None).stdout

def get(kind, name, namespace=NS):
    return json.loads(run(['kubectl','-n',namespace,'get',kind,name,'-o','json'],capture=True))

def patch(kind, name, current, operations):
    body = [{'op':'test','path':'/metadata/resourceVersion',
             'value':current['metadata']['resourceVersion']}] + operations
    run(['kubectl','-n',NS,'patch',kind,name,'--type=json','--patch-file=/dev/stdin'],
        json.dumps(body).encode())

def validate_core(core):
    spec = core['spec']
    pod = spec['template']['spec']
    containers = pod['containers']
    matches = [(i,item) for i,item in enumerate(containers) if item['name']=='core']
    if len(matches)!=1 or matches[0][1]['image'] not in ALLOWED_IMAGES:
        raise RuntimeError('Expected stage17-code-explorer-v1 Core image. Install the packaged prerequisite first.')
    if spec.get('replicas',1)!=1 or pod.get('nodeSelector',{}).get('kubernetes.io/hostname')!=NODE:
        raise RuntimeError('This installer requires the existing single Core replica on Worker02.')
    if matches[0][1].get('imagePullPolicy')=='Always':
        raise RuntimeError('Core imagePullPolicy must support the existing local-image workflow.')
    for setting in matches[0][1].get('env', []):
        if setting.get('name') in ('WEB_CONCURRENCY','UVICORN_WORKERS') and setting.get('value')!='1':
            raise RuntimeError('Only one Core process is supported in this increment.')
    args=matches[0][1].get('args', [])+matches[0][1].get('command', [])
    for position, argument in enumerate(args):
        if argument.startswith('--workers=') and argument!='--workers=1':
            raise RuntimeError('Only one Core process is supported in this increment.')
        if argument=='--workers' and (position+1>=len(args) or args[position+1]!='1'):
            raise RuntimeError('Only one Core process is supported in this increment.')
    return matches[0][0]

def upload_limit(current):
    # Preserve an existing larger (or unlimited) ingress upload limit.
    if current == '0':
        return current
    if current is None:
        return BODY_SIZE
    match = re.fullmatch(r'(\d+)([kKmMgG]?)', current)
    if not match:
        raise RuntimeError('Unknown Ingress upload limit; no rollout attempted.')
    size = int(match.group(1)) * {'': 1, 'k': 1024, 'm': 1024**2, 'g': 1024**3}[match.group(2).lower()]
    return current if size >= 16 * 1024**2 else BODY_SIZE

def builder_manifest():
    return {'apiVersion':'v1','kind':'Pod','metadata':{'name':BUILDER,'namespace':NS,
        'labels':{'app':'aegis-image-builder'}},'spec':{
        'restartPolicy':'Never','nodeSelector':{'kubernetes.io/hostname':NODE},
        'automountServiceAccountToken':False,
        'containers':[{'name':'dind','image':'docker:27-dind','imagePullPolicy':'Never',
            'args':['--storage-driver=vfs','--host=unix:///var/run/docker.sock','--tls=false'],
            'securityContext':{'privileged':True},
            'resources':{'requests':{'cpu':'500m','memory':'1Gi'},'limits':{'cpu':'4','memory':'4Gi'}},
            'volumeMounts':[{'name':'host-containerd','mountPath':'/host-containerd.sock'}]}],
        'volumes':[{'name':'host-containerd','hostPath':{
            'path':'/run/k3s/containerd/containerd.sock','type':'Socket'}}]}}

def verify_core_database_role():
    probe='''import sys
import tempfile
try:
    from app import scoped_connection
    with scoped_connection("00000000-0000-0000-0000-000000000000") as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")
            role=cur.fetchone()
            if not role or role[0]!="aegis_runtime" or role[1] or role[2]:
                raise ValueError("role")
    with tempfile.TemporaryFile() as handle:
        handle.write(b"source-intake-preflight")
except Exception:
    sys.exit("Core requires the restricted database role and a writable private temporary directory.")
print("Restricted Core database access and temporary-file support verified.")
'''
    run(['kubectl','-n',NS,'exec','-i','deployment/aegis-core','--','python','-'],probe.encode())

def main():
    source=pathlib.Path(sys.argv[1]).resolve()
    backup=pathlib.Path(sys.argv[2]).resolve()
    backup.mkdir(parents=True,exist_ok=False,mode=0o700)
    for command in ('kubectl','python3'):
        if not shutil.which(command): raise RuntimeError('Missing command: '+command)
    core=get('deployment','aegis-core')
    core_index=validate_core(core)
    add_source_mounts(core, core_index)
    base_image=core['spec']['template']['spec']['containers'][core_index]['image']
    web=get('configmap','kalisec-web-html')
    ingress=get('ingress','aegis-core')
    old_web=web.get('data',{}).get('app.js','')
    required=('function refreshNav(', 'function api(', 'X-Kalisec-Request', 'function route(')
    if not old_web or not all(value in old_web for value in required):
        raise RuntimeError('The portal does not expose the expected navigation and auth helpers.')
    previous=(source/'code_explorer_previous.js').read_text().strip()
    if old_web.count(previous)!=1 or 'KALIL_SOURCE_INTAKE_V1' in old_web:
        raise RuntimeError('Expected the unmodified Stage17 Code Explorer overlay exactly once.')
    overlay=(source.parent/'source_intake'/'source_intake.js').read_text()
    new_web=old_web.replace(previous,(source/'code_explorer.js').read_text().strip(),1)+'\n\n'+overlay+'\n'
    if len(new_web.encode())>850_000:
        raise RuntimeError('Portal ConfigMap data would exceed the installer budget.')
    if not any(p.get('path')=='/api' for rule in ingress['spec'].get('rules',[])
               for p in rule.get('http',{}).get('paths',[])):
        raise RuntimeError('Expected /api Ingress route is missing.')
    exists=run(['kubectl','-n',NS,'get','pod',BUILDER,'--ignore-not-found','-o','name'],capture=True)
    if exists.strip(): raise RuntimeError('The Source Code builder pod already exists; no rollout attempted.')
    verify_core_database_role()
    for name,data in (('core.json',core),('web.json',web),('ingress.json',ingress)):
        (backup/name).write_text(json.dumps(data,indent=2))
    (backup/'app.js').write_text(old_web)
    state={'old_image':base_image,'new_image':NEW_IMAGE,
        'old_web_sha256':hashlib.sha256(old_web.encode()).hexdigest(),
        'new_web_sha256':hashlib.sha256(new_web.encode()).hexdigest(),
        'old_body_size':ingress['metadata'].get('annotations',{}).get(ANNOTATION),
        'new_body_size':upload_limit(ingress['metadata'].get('annotations',{}).get(ANNOTATION))}
    state.update(memory_plan(core['spec']['template']['spec']['containers'][core_index]))
    state['source_volumes']=SOURCE_VOLUMES
    state['source_mounts']=SOURCE_MOUNTS
    (backup/'rollback-state.json').write_text(json.dumps(state,indent=2))
    shutil.copyfile(source/'rollback_source_intake.py',backup/'rollback_source_intake.py')
    rollback='#!/usr/bin/env bash\nset -euo pipefail\nTASK_BACKUP_DIR=$(cd -- "$(dirname -- "$0")" && pwd)\nexec python3 "$TASK_BACKUP_DIR/rollback_source_intake.py" "$TASK_BACKUP_DIR"\n'
    (backup/'ROLLBACK.sh').write_text(rollback)
    (backup/'ROLLBACK.sh').chmod(0o700)
    run(['bash','-n',str(backup/'ROLLBACK.sh')])
    (source/'Dockerfile').write_text(f'''FROM {base_image}
USER 0:0
COPY --chown=999:999 source_intake/ /app/source_intake/
COPY --chown=999:999 architecture_qwen.py smoke_source_intake.py patch_app.py /app/
RUN python /app/patch_app.py && python -m compileall -q /app/source_intake /app/architecture_qwen.py /app/app.py && rm /app/patch_app.py
USER 999:999
''')
    created=False
    live_changed=False
    try:
        print('Building the Source Code Intake image...',flush=True)
        run(['kubectl','-n',NS,'create','-f','-'],json.dumps(builder_manifest()).encode())
        created=True
        run(['kubectl','-n',NS,'wait','--for=condition=Ready','pod/'+BUILDER,'--timeout=240s'])
        for attempt in range(40):
            status=subprocess.run(['kubectl','-n',NS,'exec',BUILDER,'--','docker','info'],
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if status.returncode==0: break
            time.sleep(3)
        else: raise RuntimeError('Docker builder did not become ready.')
        run(['kubectl','--request-timeout=10m','-n',NS,'exec',BUILDER,'--','ctr',
             '--address','/host-containerd.sock','-n','k8s.io','images','export','/tmp/base.tar',base_image])
        run(['kubectl','--request-timeout=10m','-n',NS,'exec',BUILDER,'--','docker','load','-i','/tmp/base.tar'])
        run(['kubectl','-n',NS,'exec',BUILDER,'--','mkdir','-p','/workspace'])
        for name in ('Dockerfile','architecture_qwen.py','patch_app.py','smoke_source_intake.py'):
            run(['kubectl','-n',NS,'cp',str(source/name),BUILDER+':/workspace/'+name])
        run(['kubectl','-n',NS,'exec',BUILDER,'--','mkdir','-p','/workspace/source_intake'])
        for name in ('__init__.py','provider.py','analyzer.py','source_intake.py','source_worker.py'):
            run(['kubectl','-n',NS,'cp',str(source.parent/'source_intake'/name),BUILDER+':/workspace/source_intake/'+name])
        run(['kubectl','--request-timeout=30m','-n',NS,'exec',BUILDER,'--','docker','build',
             '--network=none','--pull=false','-t',NEW_IMAGE,'/workspace'])
        print('Checking source intake offline inside the new image...',flush=True)
        run(['kubectl','--request-timeout=3m','-n',NS,'exec',BUILDER,'--','docker','run','--rm',
             '--network=none','--entrypoint','python',NEW_IMAGE,'/app/smoke_source_intake.py'])
        run(['kubectl','--request-timeout=10m','-n',NS,'exec',BUILDER,'--','docker','save',
             '-o','/tmp/source-intake.tar',NEW_IMAGE])
        run(['kubectl','--request-timeout=10m','-n',NS,'exec',BUILDER,'--','ctr','--address',
             '/host-containerd.sock','-n','k8s.io','images','import','/tmp/source-intake.tar'])
        print('Keep AI Planner tabs closed while the current model request drains.',flush=True)
        run(['kubectl','--request-timeout=17m','-n',NS,'exec','-i','deployment/aegis-core','--','python','-u','-'],
            (source/'wait_for_idle.py').read_bytes())
        core=get('deployment','aegis-core')
        index=validate_core(core)
        if core['spec']['template']['spec']['containers'][index]['image'] != base_image:
            raise RuntimeError('Core image changed during the build; no rollout attempted.')
        current_web=get('configmap','kalisec-web-html')
        if current_web.get('data',{}).get('app.js')!=old_web:
            raise RuntimeError('Portal JavaScript changed during the build; no overlay applied.')
        primary=get('cluster','kalisec-pg',DATA_NS)['status']['currentPrimary']
        psql=['kubectl','-n',DATA_NS,'exec','-i',primary,'-c','postgres','--','psql',
              '-U','postgres','-d','kalisec','-X','-v','ON_ERROR_STOP=1']
        print('Applying the additive Source Code Intake schema...',flush=True)
        run(psql,(source.parent/'source_intake'/'V007__source_intake.sql').read_bytes())
        verify="""DO $$ BEGIN
          IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='aegis_runtime' AND NOT rolsuper AND NOT rolbypassrls)
          THEN RAISE EXCEPTION 'Runtime role must enforce row security'; END IF;
          IF (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='source_intake' AND c.relname IN ('jobs','captures','files')
                AND c.relrowsecurity AND c.relforcerowsecurity) <> 3
          THEN RAISE EXCEPTION 'Source Code Intake row security missing'; END IF;
        END $$;"""
        run(psql,verify.encode())
        print('Deploying the Core routes...',flush=True)
        core=get('deployment','aegis-core')
        index=validate_core(core)
        if core['spec']['template']['spec']['containers'][index]['image'] != base_image:
            raise RuntimeError('Core image changed before rollout; no image was overwritten.')
        memory_ops=add_memory_patch(core['spec']['template']['spec']['containers'][index],index,state)
        current_ingress=get('ingress','aegis-core')
        if current_ingress['metadata'].get('annotations',{}).get(ANNOTATION)!=state['old_body_size']:
            raise RuntimeError('Ingress upload limit changed during the build; no rollout attempted.')
        print('Core memory request: '+str(state['new_memory_requests_value'])+
              '; limit: '+str(state['new_memory_limits_value']),flush=True)
        live_changed=True
        patch('deployment','aegis-core',core,[
            {'op':'test','path':f'/spec/template/spec/containers/{index}/name','value':'core'},
            {'op':'test','path':f'/spec/template/spec/containers/{index}/image','value':base_image},
            {'op':'replace','path':f'/spec/template/spec/containers/{index}/image','value':NEW_IMAGE}]
            +memory_ops+add_source_mounts(core,index))
        run(['kubectl','-n',NS,'rollout','status','deployment/aegis-core','--timeout=300s'])
        run(['kubectl','-n',NS,'exec','deployment/aegis-core','--','python','-c',
             "from app import app; import ai_reasoner; paths={r.path for r in app.routes}; assert '/api/source-code/connectors' in paths; assert '/api/source-code/uploads' in paths; assert '/api/code-explorer/snapshots/{snapshot_id}/explain' in paths; assert ai_reasoner.OUTPUT_CONTRACT=='fixed-operation-keys-v5'; print('Source Code Intake routes loaded; existing Qwen model and planner retained.')"])
        ingress=get('ingress','aegis-core')
        if ingress['metadata'].get('annotations',{}).get(ANNOTATION)!=state['old_body_size']:
            raise RuntimeError('Ingress upload limit changed during rollout; limit was not overwritten.')
        annotation_path='/metadata/annotations/'+ANNOTATION.replace('~','~0').replace('/','~1')
        ops=[]
        if 'annotations' not in ingress['metadata']:
            ops.append({'op':'add','path':'/metadata/annotations','value':{}})
        ops.append({'op':'add','path':annotation_path,'value':state['new_body_size']})
        patch('ingress','aegis-core',ingress,ops)
        web=get('configmap','kalisec-web-html')
        if web.get('data',{}).get('app.js')!=old_web:
            raise RuntimeError('Portal changed during rollout; overlay was not applied.')
        patch('configmap','kalisec-web-html',web,[{'op':'replace','path':'/data/app.js','value':new_web}])
        run(['kubectl','-n',NS,'rollout','restart','deployment/kalisec-web'])
        run(['kubectl','-n',NS,'rollout','status','deployment/kalisec-web','--timeout=300s'])
        live_changed=False
        print('Source Code Intake deployed. Hard-refresh the portal and open Source Code.')
        print('Validate the fictional source ZIP, source browsing, architecture and one source-aware Qwen explanation.')
        print('Rollback: '+str(backup/'ROLLBACK.sh'))
    except BaseException:
        if live_changed:
            print('Deployment failed after a live change; restoring prior application fields.',file=sys.stderr)
            result=subprocess.run([sys.executable,str(backup/'rollback_source_intake.py'),str(backup)])
            if result.returncode: print('Rollback needs attention: '+str(backup/'ROLLBACK.sh'),file=sys.stderr)
        raise
    finally:
        if created:
            subprocess.run(['kubectl','-n',NS,'delete','pod',BUILDER,'--ignore-not-found','--wait=false'],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

if __name__=='__main__':
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        main()
    except (RuntimeError,subprocess.CalledProcessError,KeyError,ValueError,OSError) as error:
        print('Source Code Intake deployment stopped: '+str(error),file=sys.stderr)
        sys.exit(1)
