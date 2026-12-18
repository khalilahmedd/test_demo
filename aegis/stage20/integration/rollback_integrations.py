"""Restore owned Stage20 fields, retaining connector data and edited policies."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

NS='kalisec-core'
OLD_IMAGE='localhost/aegis/core:stage19-private-pdf-v2'
NEW_IMAGE='localhost/aegis/core:stage20-integrations-v1'
MANAGER='integrations-manager'
ACCOUNT='kalisec-integrations-manager'
MARKER='kalisec.io/integrations-release'
MARKER_PATH='/metadata/annotations/kalisec.io~1integrations-release'
ALLOWED={('ConfigMap','kalisec-source-connectors'),('Secret','kalisec-source-credentials'),
         ('ConfigMap','kalisec-integrations-policy'),('Secret',ACCOUNT),('ServiceAccount',ACCOUNT),('Role',ACCOUNT),('RoleBinding',ACCOUNT)}


def run(args,data=None,capture=False,timeout=90):
    return subprocess.run(args,input=data,check=True,timeout=timeout,stderr=subprocess.PIPE,
                          stdout=subprocess.PIPE if capture else None).stdout


def describe(error):
    if isinstance(error,subprocess.CalledProcessError): return 'command exit '+str(error.returncode)
    if isinstance(error,RuntimeError): return str(error)
    return type(error).__name__


def get(kind,name,optional=False):
    args=['kubectl','--request-timeout=30s','-n',NS,'get',kind,name,'-o','json']
    if optional: args.append('--ignore-not-found')
    raw=run(args,capture=True,timeout=40)
    return json.loads(raw) if raw.strip() else None


def patch(kind,name,current,operations):
    body=[{'op':'test','path':'/metadata/resourceVersion','value':current['metadata']['resourceVersion']}] + operations
    run(['kubectl','--request-timeout=30s','-n',NS,'patch',kind,name,'--type=json','--patch-file=/dev/stdin'],json.dumps(body).encode(),timeout=40)


def restore(kind,name,changes):
    for attempt in range(3):
        current=get(kind,name); operations,notices=changes(current)
        if not operations: return False,notices
        try: patch(kind,name,current,operations); return True,notices
        except subprocess.CalledProcessError as error:
            value=(error.stderr or b'').decode('utf-8','replace').lower()
            retry=any(marker in value for marker in ('conflict','test failed','test operation','testing value','test is unsuccessful'))
            if not retry or attempt==2: return False,notices+[describe(error)]
    raise RuntimeError('Invalid rollback retry state')


def core_changes(current,state):
    if current['metadata']['uid']!=state['core_uid']: return [],['Core identity changed; it was retained']
    pod=current['spec']['template']['spec']; matches=[(i,c) for i,c in enumerate(pod['containers']) if c['name']=='core']
    if len(matches)!=1: return [],['Core container cannot be identified uniquely']
    index,container=matches[0]; owner=current['metadata'].get('annotations',{}).get(MARKER)
    if owner is None:
        if container['image']==state['old_image'] and not any(c.get('name')==MANAGER for c in pod['containers']): return [],[]
        return [],['Core has no matching release ownership; it was retained']
    if owner!=state['release_uuid'] or container['image']!=state['new_image']: return [],['Core belongs to another release or image; it was retained']
    managers=[(i,c) for i,c in enumerate(pod['containers']) if c.get('name')==MANAGER]
    if len(managers)!=1 or managers[0][1]!=state['manager']: return [],['Manager configuration changed independently; it was retained']
    expected={'serviceAccountName':ACCOUNT,'serviceAccount':ACCOUNT,'automountServiceAccountToken':False}
    if any(key not in pod or pod[key]!=value for key,value in expected.items()): return [],['Pod service-account configuration changed independently; it was retained']
    owned_names={v['name'] for v in state['volumes']}
    for other in pod.get('containers',[])+pod.get('initContainers',[])+pod.get('ephemeralContainers',[]):
        if other.get('name') not in ('core',MANAGER) and any(m.get('name') in owned_names for m in other.get('volumeMounts',[])):
            return [],['Another container references an owned volume; it was retained']
    base=f'/spec/template/spec/containers/{index}'
    operations=[{'op':'test','path':MARKER_PATH,'value':state['release_uuid']},
        {'op':'test','path':base+'/name','value':'core'}, {'op':'test','path':base+'/image','value':state['new_image']},
        {'op':'replace','path':base+'/image','value':state['old_image']}]
    for root,field,actual,owned,had in ((base,'volumeMounts',container.get('volumeMounts',[]),state['core_mounts'],state['had_core_mounts']),
        ('/spec/template/spec','volumes',pod.get('volumes',[]),state['volumes'],state['had_volumes'])):
        names={value['name'] for value in owned}; selected=[(i,v) for i,v in enumerate(actual) if v.get('name') in names]
        if len(selected)!=len(owned) or any(sum(v==expected for _,v in selected)!=1 for expected in owned):
            return [],['An owned mount or volume changed independently; it was retained']
        operations.extend({'op':'test','path':root+'/'+field+'/'+str(i),'value':v} for i,v in selected)
        if not had and len(selected)==len(actual): operations.append({'op':'remove','path':root+'/'+field})
        else: operations.extend({'op':'remove','path':root+'/'+field+'/'+str(i)} for i,_ in sorted(selected,reverse=True))
    manager_index,manager=managers[0]
    operations.extend([{'op':'test','path':f'/spec/template/spec/containers/{manager_index}','value':manager},
                       {'op':'remove','path':f'/spec/template/spec/containers/{manager_index}'}])
    for key,value in expected.items():
        path='/spec/template/spec/'+key
        operations.append({'op':'test','path':path,'value':value})
        old=state['old_pod_fields'][key]
        operations.append({'op':'replace','path':path,'value':old['value']} if old['present'] else {'op':'remove','path':path})
    return operations+[{'op':'remove','path':MARKER_PATH}],[]


def web_changes(current,state,old):
    if current['metadata']['uid']!=state['web_uid']: return [],['Portal identity changed; it was retained']
    owner=current['metadata'].get('annotations',{}).get(MARKER)
    if owner is None: return [],[]
    if owner!=state['release_uuid']: return [],['Portal belongs to another release; it was retained']
    script=current.get('data',{}).get('app.js','')
    if hashlib.sha256(script.encode()).hexdigest()!=state['new_web_sha256']: return [],['Portal content changed independently; it was retained']
    return [{'op':'test','path':MARKER_PATH,'value':owner},{'op':'test','path':'/data/app.js','value':script},
            {'op':'replace','path':'/data/app.js','value':old},{'op':'remove','path':MARKER_PATH}],[]


def signature(value):
    result=json.loads(json.dumps(value))
    for field in ('uid','resourceVersion','creationTimestamp','managedFields','generation','selfLink'): result['metadata'].pop(field,None)
    result.pop('status',None)
    return hashlib.sha256(json.dumps(result,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def delete_owned(current,entry):
    kind,name=entry['kind'],entry['name']
    plurals={'ConfigMap':'configmaps','Secret':'secrets','ServiceAccount':'serviceaccounts','Role':'roles','RoleBinding':'rolebindings'}
    api='/apis/rbac.authorization.k8s.io/v1' if kind in ('Role','RoleBinding') else '/api/v1'
    path=api+'/namespaces/'+NS+'/'+plurals[kind]+'/'+name
    options={'apiVersion':'v1','kind':'DeleteOptions','propagationPolicy':'Background',
        'preconditions':{'uid':current['metadata']['uid'],'resourceVersion':current['metadata']['resourceVersion']}}
    # kubectl raw DELETE accepts stdin DeleteOptions, keeping both CAS guards.
    run(['kubectl','--request-timeout=30s','delete','--raw',path,'-f','-'],json.dumps(options).encode(),capture=True,timeout=40)


def cleanup_support(state):
    failures=[]
    for entry in reversed(state['created_resources']):
        if (entry.get('kind'),entry.get('name')) not in ALLOWED: raise RuntimeError('Backup contains an unsupported resource identity')
        if entry['retain'] or (entry['kind'],entry['name']) in {('ConfigMap','kalisec-source-connectors'),('Secret','kalisec-source-credentials')}:
            continue  # Source connector metadata and credentials always survive.
        try:
            current=get(entry['kind'],entry['name'],True)
            if current is None: continue
            owned=(current['metadata'].get('annotations',{}).get(MARKER)==state['release_uuid']
                and (entry['uid'] is None or current['metadata']['uid']==entry['uid']))
            if not owned or signature(current)!=entry['signature']:
                if entry['name']=='kalisec-integrations-policy':
                    print('Edited GitLab server policy retained.')
                else: failures.append(entry['kind']+'/'+entry['name']+' changed independently; retained')
                continue
            delete_owned(current,entry)
        except Exception as error:
            failures.append(entry['kind']+'/'+entry['name']+': '+describe(error))
    return failures


def load_state(backup):
    state=json.loads((backup/'rollback-state.json').read_text()); old=(backup/'app.js').read_text()
    if state.get('old_image')!=OLD_IMAGE or state.get('new_image')!=NEW_IMAGE or re.fullmatch('[0-9a-f]{32}',str(state.get('release_uuid',''))) is None:
        raise RuntimeError('Backup does not identify the reviewed Stage20 upgrade')
    if hashlib.sha256(old.encode()).hexdigest()!=state.get('old_web_sha256'): raise RuntimeError('Backed-up portal content does not match its digest')
    if not isinstance(state.get('created_resources'),list): raise RuntimeError('Backup resource inventory is invalid')
    return state,old


def main(backup=None,recovery=False):
    if backup is None:
        backup=Path(sys.argv[1]).resolve(); recovery=sys.argv[2:]==['--recovery']
        if sys.argv[2:] and not recovery: raise RuntimeError('Unknown rollback option')
    else: backup=Path(backup).resolve()
    state,old=load_state(backup)
    current=get('deployment','aegis-core'); operations,notes=core_changes(current,state)
    if notes:
        print('Rollback stopped: '+'; '.join(notes),file=sys.stderr); return 1
    if operations and not recovery:
        print('Pause new Settings, source, evidence, PDF and model work until rollback completes.',flush=True)
        run(['kubectl','--request-timeout=17m','-n',NS,'exec','-i','deployment/aegis-core','-c','core','--','python','-u','-'],
            (backup/'wait_for_work.py').read_bytes(),timeout=1030)
    failures=[]; changed={}
    for name,kind,resource,changes in (
        ('web','configmap','kalisec-web-html',lambda value:web_changes(value,state,old)),
        ('core','deployment','aegis-core',lambda value:core_changes(value,state))):
        try:
            changed[name],notices=restore(kind,resource,changes); failures.extend(name+': '+n for n in notices)
        except Exception as error: changed[name]=False; failures.append(name+': '+describe(error))
    core_ready=not changed.get('core')
    for name in ('web','core'):
        if not changed[name]: continue
        deployment='kalisec-web' if name=='web' else 'aegis-core'
        try:
            if name=='web': run(['kubectl','-n',NS,'rollout','restart','deployment/'+deployment])
            run(['kubectl','-n',NS,'rollout','status','deployment/'+deployment,'--timeout=300s'],timeout=330)
            if name=='core': core_ready=True
        except Exception as error: failures.append(deployment+': '+describe(error))
    if core_ready:
        try:
            current=get('deployment','aegis-core'); ops,notes=core_changes(current,state)
            if ops or notes or any(c.get('name')==MANAGER for c in current['spec']['template']['spec']['containers']):
                failures.append('Manager fields remain in use; support resources retained')
            else: failures.extend(cleanup_support(state))
        except Exception as error: failures.append('Support cleanup: '+describe(error))
    else: failures.append('Core rollout is not verified; support resources retained')
    print('Source connector data, private PDFs, assessment evidence and edited GitLab server policies were retained.')
    if failures:
        for failure in failures: print('- '+failure,file=sys.stderr)
        return 1
    print('Owned Stage20 application fields and unchanged support resources were restored.')
    return 0


if __name__=='__main__':
    try: raise SystemExit(main())
    except Exception as error: raise SystemExit('Integrations rollback stopped: '+describe(error))
