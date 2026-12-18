"""Deploy the additive Code Explorer on a supported current Core image.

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
ALLOWED_IMAGES = {'localhost/aegis/core:stage14-qwen3-json-v5', 'localhost/aegis/core:stage16-private-pdf-v1'}
NEW_IMAGE = 'localhost/aegis/core:stage17-code-explorer-v1'
BUILDER = 'kalil-code-explorer-v1-builder'
NODE = 'lts-worker-02.ad.ashalholding.com'
ANNOTATION = 'nginx.ingress.kubernetes.io/proxy-body-size'
BODY_SIZE = '3m'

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
    new_request=old_request if quantity_bytes(old_request)>=256*1024**2 else '256Mi'
    minimum=max(Decimal(1024**3),quantity_bytes(new_request))
    new_limit=old_limit if quantity_bytes(old_limit)>=minimum else (
        new_request if quantity_bytes(new_request)>1024**3 else '1Gi')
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
        raise RuntimeError('Expected stage14-qwen3-json-v5 or stage16-private-pdf-v1 Core image.')
    if spec.get('replicas',1)!=1 or pod.get('nodeSelector',{}).get('kubernetes.io/hostname')!=NODE:
        raise RuntimeError('This installer requires the existing single Core replica on Worker02.')
    if matches[0][1].get('imagePullPolicy')=='Always':
        raise RuntimeError('Core imagePullPolicy must support the existing local-image workflow.')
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
    return current if size >= 3 * 1024**2 else BODY_SIZE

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
try:
    from app import scoped_connection
    with scoped_connection("00000000-0000-0000-0000-000000000000") as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")
            role=cur.fetchone()
            if not role or role[0]!="aegis_runtime" or role[1] or role[2]:
                raise ValueError("role")
except Exception:
    sys.exit("Core database role could not be verified as the restricted runtime role.")
print("The actual Core database connection uses the restricted runtime role.")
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
    base_image=core['spec']['template']['spec']['containers'][core_index]['image']
    web=get('configmap','kalisec-web-html')
    ingress=get('ingress','aegis-core')
    old_web=web.get('data',{}).get('app.js','')
    required=('function refreshNav(', 'function api(', 'X-Kalisec-Request', 'function route(')
    if not old_web or not all(value in old_web for value in required):
        raise RuntimeError('The portal does not expose the expected navigation and auth helpers.')
    if 'KALIL_CODE_EXPLORER_V1' in old_web:
        raise RuntimeError('The Code Explorer overlay is already present.')
    overlay=(source/'code_explorer.js').read_text()
    new_web=old_web+'\n\n'+overlay+'\n'
    if len(new_web.encode())>850_000:
        raise RuntimeError('Portal ConfigMap data would exceed the installer budget.')
    if not any(p.get('path')=='/api' for rule in ingress['spec'].get('rules',[])
               for p in rule.get('http',{}).get('paths',[])):
        raise RuntimeError('Expected /api Ingress route is missing.')
    exists=run(['kubectl','-n',NS,'get','pod',BUILDER,'--ignore-not-found','-o','name'],capture=True)
    if exists.strip(): raise RuntimeError('The Code Explorer builder pod already exists; no rollout attempted.')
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
    (backup/'rollback-state.json').write_text(json.dumps(state,indent=2))
    shutil.copyfile(source/'rollback_code_explorer.py',backup/'rollback_code_explorer.py')
    rollback='#!/usr/bin/env bash\nset -euo pipefail\nTASK_BACKUP_DIR=$(cd -- "$(dirname -- "$0")" && pwd)\nexec python3 "$TASK_BACKUP_DIR/rollback_code_explorer.py" "$TASK_BACKUP_DIR"\n'
    (backup/'ROLLBACK.sh').write_text(rollback)
    (backup/'ROLLBACK.sh').chmod(0o700)
    run(['bash','-n',str(backup/'ROLLBACK.sh')])
    (source/'Dockerfile').write_text(f'''FROM {base_image}
USER 0:0
COPY --chown=999:999 code_explorer.py architecture_qwen.py smoke_code_explorer.py patch_app.py /app/
RUN python /app/patch_app.py && python -m py_compile /app/code_explorer.py /app/architecture_qwen.py /app/app.py && rm /app/patch_app.py
USER 999:999
''')
    created=False
    live_changed=False
    try:
        print('Building the Code Explorer image...',flush=True)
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
        for name in ('Dockerfile','code_explorer.py','architecture_qwen.py','patch_app.py','smoke_code_explorer.py'):
            run(['kubectl','-n',NS,'cp',str(source/name),BUILDER+':/workspace/'+name])
        run(['kubectl','--request-timeout=30m','-n',NS,'exec',BUILDER,'--','docker','build',
             '--network=none','--pull=false','-t',NEW_IMAGE,'/workspace'])
        print('Checking the Code Explorer offline inside the new image...',flush=True)
        run(['kubectl','--request-timeout=3m','-n',NS,'exec',BUILDER,'--','docker','run','--rm',
             '--network=none','--entrypoint','python',NEW_IMAGE,'/app/smoke_code_explorer.py'])
        run(['kubectl','--request-timeout=10m','-n',NS,'exec',BUILDER,'--','docker','save',
             '-o','/tmp/code-explorer.tar',NEW_IMAGE])
        run(['kubectl','--request-timeout=10m','-n',NS,'exec',BUILDER,'--','ctr','--address',
             '/host-containerd.sock','-n','k8s.io','images','import','/tmp/code-explorer.tar'])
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
        print('Applying the additive Code Explorer schema...',flush=True)
        run(psql,(source/'V006__code_explorer.sql').read_bytes())
        verify="""DO $$ BEGIN
          IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='aegis_runtime' AND NOT rolsuper AND NOT rolbypassrls)
          THEN RAISE EXCEPTION 'Runtime role must enforce row security'; END IF;
          IF (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='architecture' AND c.relname IN ('snapshots','context_links','explanations')
                AND c.relrowsecurity AND c.relforcerowsecurity) <> 3
          THEN RAISE EXCEPTION 'Code Explorer row security missing'; END IF;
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
            {'op':'replace','path':f'/spec/template/spec/containers/{index}/image','value':NEW_IMAGE}]+memory_ops)
        run(['kubectl','-n',NS,'rollout','status','deployment/aegis-core','--timeout=300s'])
        run(['kubectl','-n',NS,'exec','deployment/aegis-core','--','python','-c',
             "from app import app; import ai_reasoner; paths={r.path for r in app.routes}; assert '/api/code-explorer/snapshots' in paths; assert '/api/code-explorer/snapshots/{snapshot_id}/explain' in paths; assert ai_reasoner.OUTPUT_CONTRACT=='fixed-operation-keys-v5'; print('Code Explorer routes loaded; existing Qwen contract retained.')"])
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
        print('Code Explorer deployed. Hard-refresh the portal and import the fictional sample graph.')
        print('Validate graph navigation, evidence links, export and one selected-component Qwen explanation.')
        print('Rollback: '+str(backup/'ROLLBACK.sh'))
    except BaseException:
        if live_changed:
            print('Deployment failed after a live change; restoring prior application fields.',file=sys.stderr)
            result=subprocess.run([sys.executable,str(backup/'rollback_code_explorer.py'),str(backup)])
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
        print('Code Explorer deployment stopped: '+str(error),file=sys.stderr)
        sys.exit(1)
