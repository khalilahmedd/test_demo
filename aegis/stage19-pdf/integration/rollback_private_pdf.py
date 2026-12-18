"""Restore only owned PDF-upgrade application fields; retain schema and evidence."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

NS = 'kalisec-core'
OLD_IMAGE = 'localhost/aegis/core:stage19-assessment-context-v1'
NEW_IMAGE = 'localhost/aegis/core:stage19-private-pdf-v2'
MARKER = 'kalisec.io/private-pdf-release'
MARKER_PATH = '/metadata/annotations/kalisec.io~1private-pdf-release'


def run(args, data=None, capture=False, timeout=90):
    return subprocess.run(args, input=data, check=True, timeout=timeout, stderr=subprocess.PIPE,
                          stdout=subprocess.PIPE if capture else None).stdout


def describe(error):
    if isinstance(error, subprocess.CalledProcessError): return 'command exit ' + str(error.returncode)
    if isinstance(error, RuntimeError): return str(error)
    return type(error).__name__


def get(kind, name):
    return json.loads(run(['kubectl', '--request-timeout=30s', '-n', NS, 'get', kind, name, '-o', 'json'], capture=True, timeout=40))


def patch(kind, name, current, operations):
    body = [{'op': 'test', 'path': '/metadata/resourceVersion', 'value': current['metadata']['resourceVersion']}] + operations
    run(['kubectl', '--request-timeout=30s', '-n', NS, 'patch', kind, name, '--type=json', '--patch-file=/dev/stdin'], json.dumps(body).encode(), timeout=40)


def retryable(error):
    # Inspect stderr only to classify conflicts; never echo it or command arguments.
    value = (error.stderr or b'').decode('utf-8', 'replace').lower()
    return any(token in value for token in ('(conflict)', 'http 409', 'status code 409', '"code":409',
        '"code": 409', 'the object has been modified', 'test failed', 'test operation', 'testing value', 'test is unsuccessful'))


def restore(kind, name, changes):
    for attempt in range(3):
        current = get(kind, name)
        operations, notices = changes(current)
        if not operations: return False, notices
        try:
            patch(kind, name, current, operations)
            return True, notices
        except subprocess.CalledProcessError as error:
            if not retryable(error) or attempt == 2: return False, notices + [describe(error)]
    raise RuntimeError('Rollback retry state is invalid')


def core_changes(current, state):
    if current.get('metadata', {}).get('uid') != state['core_uid']:
        return [], ['Core deployment identity changed; it was retained']
    matches = [(i, c) for i, c in enumerate(current['spec']['template']['spec']['containers']) if c['name'] == 'core']
    if len(matches) != 1: return [], ['Core container cannot be identified uniquely; it was retained']
    index, container = matches[0]
    owner = current['metadata'].get('annotations', {}).get(MARKER)
    if owner is None:
        if container['image'] not in (state['old_image'], state['new_image']):
            return [], ['Core image changed independently; it was retained']
        return [], []
    if owner != state['release_uuid']: return [], ['Core belongs to a different PDF release; it was retained']
    if container['image'] != state['new_image']: return [], ['Core image changed independently; it was retained']
    base = f'/spec/template/spec/containers/{index}'
    return [{'op': 'test', 'path': MARKER_PATH, 'value': state['release_uuid']},
            {'op': 'test', 'path': base+'/name', 'value': 'core'},
            {'op': 'test', 'path': base+'/image', 'value': state['new_image']},
            {'op': 'replace', 'path': base+'/image', 'value': state['old_image']},
            {'op': 'remove', 'path': MARKER_PATH}], []


def web_changes(current, state, old):
    if current.get('metadata', {}).get('uid') != state['web_uid']:
        return [], ['Portal ConfigMap identity changed; it was retained']
    owner = current['metadata'].get('annotations', {}).get(MARKER)
    if owner is None: return [], []
    if owner != state['release_uuid']: return [], ['Portal belongs to a different PDF release; it was retained']
    script = current.get('data', {}).get('app.js', '')
    digest = hashlib.sha256(script.encode()).hexdigest()
    if digest != state['new_web_sha256']: return [], ['Portal JavaScript changed independently; it was retained']
    return [{'op': 'test', 'path': MARKER_PATH, 'value': state['release_uuid']},
            {'op': 'test', 'path': '/data/app.js', 'value': script},
            {'op': 'replace', 'path': '/data/app.js', 'value': old},
            {'op': 'remove', 'path': MARKER_PATH}], []


def load_state(backup):
    state = json.loads((backup/'rollback-state.json').read_text())
    if state.get('old_image') != OLD_IMAGE or state.get('new_image') != NEW_IMAGE:
        raise RuntimeError('Backup does not describe the reviewed forward PDF upgrade')
    if not isinstance(state.get('release_uuid'), str) or re.fullmatch('[0-9a-f]{32}', state['release_uuid']) is None:
        raise RuntimeError('Backup release ownership marker is invalid')
    for key in ('core_uid', 'web_uid'):
        if not isinstance(state.get(key), str) or not state[key]: raise RuntimeError('Backup resource identity is missing')
    for key in ('old_web_sha256', 'new_web_sha256'):
        if not isinstance(state.get(key), str) or re.fullmatch('[0-9a-f]{64}', state[key]) is None:
            raise RuntimeError('Backup script digest is invalid')
    old = (backup/'app.js').read_text()
    if hashlib.sha256(old.encode()).hexdigest() != state['old_web_sha256']:
        raise RuntimeError('Backed-up portal script does not match its recorded digest')
    return state, old


def main(backup=None, recovery=None):
    if backup is None:
        backup = Path(sys.argv[1]).resolve()
        recovery = sys.argv[2:] == ['--recovery']
        if sys.argv[2:] and not recovery: raise RuntimeError('Unknown rollback option')
    else:
        backup = Path(backup).resolve()
    state, old = load_state(backup)
    current = get('deployment', 'aegis-core')
    operations, notes = core_changes(current, state)
    if notes:
        print('Rollback stopped: ' + '; '.join(notes), file=sys.stderr)
        return 1
    if operations and not recovery:
        print('Pause new work while model and durable jobs drain before rollback.', flush=True)
        run(['kubectl', '--request-timeout=17m', '-n', NS, 'exec', '-i', 'deployment/aegis-core', '-c', 'core', '--', 'python', '-u', '-'],
            (backup/'wait_for_work.py').read_bytes(), timeout=1030)
    failures, changed = [], {'web': False, 'core': False}
    for label, kind, name, changes in (
        ('web', 'configmap', 'kalisec-web-html', lambda value: web_changes(value, state, old)),
        ('core', 'deployment', 'aegis-core', lambda value: core_changes(value, state))):
        try:
            changed[label], notices = restore(kind, name, changes)
            failures.extend(label + ': ' + notice for notice in notices)
        except Exception as error:
            failures.append(label + ': ' + describe(error))
    checks = []
    if changed['web']:
        try:
            run(['kubectl', '-n', NS, 'rollout', 'restart', 'deployment/kalisec-web'])
            checks.append('kalisec-web')
        except Exception as error: failures.append('Portal restart: ' + describe(error))
    if changed['core']: checks.append('aegis-core')
    for deployment in checks:
        try:
            run(['kubectl', '-n', NS, 'rollout', 'status', 'deployment/'+deployment, '--timeout=300s'], timeout=330)
        except Exception as error: failures.append(deployment + ': ' + describe(error))
    print('PDF data, schema, source captures and Assessment Evidence were retained. Storage and ingress were not changed.')
    if failures:
        print('Rollback restored only the fields it could own; review is required:', file=sys.stderr)
        for failure in failures: print('- ' + failure, file=sys.stderr)
        return 1
    print('Owned application fields were restored; unowned fields were left unchanged.')
    return 0


if __name__ == '__main__':
    try: raise SystemExit(main())
    except Exception as error: raise SystemExit('PDF rollback stopped: ' + describe(error))
