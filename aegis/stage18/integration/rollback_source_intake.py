"""Restore only installer-owned application fields; retain all evidence data.

Each resource is fetched immediately before its compare-and-swap patch. A
conflict on one resource does not prevent recovery of the others. Core image
and memory changes are patched together, preserving unrelated configuration.
"""
import hashlib
import json
import pathlib
import subprocess
import sys

NS = 'kalisec-core'
ANNOTATION = 'nginx.ingress.kubernetes.io/proxy-body-size'
MAX_PATCH_ATTEMPTS = 3

def run(args, data=None, capture=False):
    return subprocess.run(args, input=data, check=True,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE).stdout

def get(kind, name):
    return json.loads(run(['kubectl', '-n', NS, 'get', kind, name, '-o', 'json'], capture=True))

def patch(kind, name, current, operations):
    body = [{'op': 'test', 'path': '/metadata/resourceVersion',
             'value': current['metadata']['resourceVersion']}] + operations
    run(['kubectl', '-n', NS, 'patch', kind, name, '--type=json',
         '--patch-file=/dev/stdin'], json.dumps(body).encode())

def _retryable_patch_error(error):
    """Retry only a reported conflict or JSON Patch test failure."""
    message = error.stderr or b''
    if isinstance(message, bytes):
        message = message.decode('utf-8', 'replace')
    message = message.lower()
    return any(marker in message for marker in (
        '(conflict)', 'status code 409', 'http 409', '"code":409', '"code": 409',
        'the object has been modified', 'test failed', 'test operation',
        'testing value', 'test is unsuccessful',
    ))


def _error_description(error):
    if isinstance(error, subprocess.CalledProcessError):
        message = error.stderr or b''
        if isinstance(message, bytes):
            message = message.decode('utf-8', 'replace')
        # Do not echo input patches, full command arguments or backup contents.
        lines = message.strip().splitlines()
        detail = lines[-1][:300] if lines else 'no diagnostic returned'
        return 'kubectl exit %s: %s' % (error.returncode, detail)
    return str(error)


def _restore_resource(kind, name, build_changes):
    """build_changes returns owned operations plus independent-change notices."""
    for attempt in range(MAX_PATCH_ATTEMPTS):
        current = get(kind, name)
        operations, notices = build_changes(current)
        if not operations:
            return False, notices
        try:
            patch(kind, name, current, operations)
            return True, notices
        except subprocess.CalledProcessError as error:
            if not _retryable_patch_error(error) or attempt + 1 == MAX_PATCH_ATTEMPTS:
                return False, notices + [_error_description(error)]
            # Re-fetch and re-check exact fields before retrying; a stale patch
            # must never overwrite an independently changed value.
    raise RuntimeError('Unreachable rollback retry state')


def _core_changes(current, state):
    containers = current['spec']['template']['spec']['containers']
    matches = [(i, item) for i, item in enumerate(containers) if item['name'] == 'core']
    if len(matches) != 1:
        return [], ['Core container could not be identified uniquely; Core was left unchanged.']
    index, container = matches[0]
    image = container['image']
    if image not in (state['old_image'], state['new_image']):
        # Do not lower resources for an independently deployed application image.
        return [], ['Core image changed independently; Core image and memory were left unchanged.']
    base = '/spec/template/spec/containers/%d' % index
    operations = []
    notices = []
    if image != state['old_image']:
        operations.extend([
            {'op': 'test', 'path': base + '/image', 'value': state['new_image']},
            {'op': 'replace', 'path': base + '/image', 'value': state['old_image']},
        ])
    memory_changes = []
    memory_conflicts = []
    if state.get('memory_changed') is True:
        resources = container.get('resources') or {}
        for category in ('limits', 'requests'):
            old = state['old_memory_%s_value' % category]
            new = state['new_memory_%s_value' % category]
            if old == new:
                continue
            value = (resources.get(category) or {}).get('memory')
            if value == old:
                continue
            if value != new:
                memory_conflicts.append(
                    'Core memory %s changed independently; the memory request/limit pair was left unchanged.'
                    % category
                )
                continue
            path = base + '/resources/' + category + '/memory'
            memory_changes.append({'op': 'test', 'path': path, 'value': new})
            memory_changes.append({'op': 'remove', 'path': path} if old is None else {
                'op': 'replace', 'path': path, 'value': old,
            })
        # Preserve a coherent request/limit pair if either leaf was independently
        # edited; still restore an installer-owned image in the same resource.
        if memory_conflicts:
            notices.extend(memory_conflicts)
        else:
            operations.extend(memory_changes)
    owned_mounts={item['name']:item for item in state.get('source_mounts', [])}
    retained_references=set()
    pod=current['spec']['template']['spec']
    for other in pod.get('containers', [])+pod.get('initContainers', [])+pod.get('ephemeralContainers', []):
        for mount in other.get('volumeMounts', []):
            if other is container and mount==owned_mounts.get(mount.get('name')):
                continue
            retained_references.add(mount.get('name'))
    for prefix, current_items, owned_items in (
            (base+'/volumeMounts',container.get('volumeMounts', []),state.get('source_mounts', [])),
            ('/spec/template/spec/volumes',current['spec']['template']['spec'].get('volumes', []),state.get('source_volumes', []))):
        # Remove in descending index order so a previous deletion cannot shift
        # the index of the next field. Independently modified entries are kept.
        owned={item['name']:item for item in owned_items}
        for item_index in range(len(current_items)-1,-1,-1):
            item=current_items[item_index]
            if item.get('name') not in owned:
                continue
            if prefix.endswith('/volumes') and item.get('name') in retained_references:
                notices.append('A source volume is still referenced by an independently changed mount; it was retained.')
                continue
            if item!=owned[item['name']]:
                notices.append('A source mount or volume changed independently; it was retained.')
                continue
            operations.extend([{'op':'test','path':prefix+'/'+str(item_index),'value':item},
                               {'op':'remove','path':prefix+'/'+str(item_index)}])
    if operations:
        operations.insert(0, {'op': 'test', 'path': base + '/name', 'value': 'core'})
    return operations, notices


def _web_changes(current, state, old_web):
    current_web = current.get('data', {}).get('app.js', '')
    current_hash = hashlib.sha256(current_web.encode()).hexdigest()
    if current_hash == state['old_web_sha256']:
        return [], []
    if current_hash != state['new_web_sha256']:
        return [], ['Portal JavaScript changed independently; it was left unchanged.']
    return [{'op': 'replace', 'path': '/data/app.js', 'value': old_web}], []


def _ingress_changes(current, state):
    value = (current['metadata'].get('annotations') or {}).get(ANNOTATION)
    if value == state['old_body_size']:
        return [], []
    if value != state['new_body_size']:
        return [], ['Ingress upload limit changed independently; it was left unchanged.']
    path = '/metadata/annotations/' + ANNOTATION.replace('~', '~0').replace('/', '~1')
    change = {'op': 'remove', 'path': path} if state['old_body_size'] is None else {
        'op': 'replace', 'path': path, 'value': state['old_body_size'],
    }
    return [change], []


def main():
    backup = pathlib.Path(sys.argv[1]).resolve()
    state = json.loads((backup / 'rollback-state.json').read_text())
    failures = []
    changed = {'web': False, 'core': False, 'ingress': False}

    def attempt(label, key, kind, name, build_changes):
        try:
            changed[key], notices = _restore_resource(kind, name, build_changes)
            failures.extend(label + ': ' + notice for notice in notices)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError,
                subprocess.CalledProcessError) as error:
            failures.append(label + ': ' + _error_description(error))

    # A missing/damaged local JS backup must not block Core or Ingress recovery.
    try:
        old_web = (backup / 'app.js').read_text()
        if hashlib.sha256(old_web.encode()).hexdigest() != state['old_web_sha256']:
            raise ValueError('Backed-up portal JavaScript hash does not match rollback state.')
        attempt('Portal', 'web', 'configmap', 'kalisec-web-html',
                lambda current: _web_changes(current, state, old_web))
    except (OSError, ValueError, KeyError) as error:
        failures.append('Portal: ' + _error_description(error))
    attempt('Core', 'core', 'deployment', 'aegis-core',
            lambda current: _core_changes(current, state))
    attempt('Ingress', 'ingress', 'ingress', 'aegis-core',
            lambda current: _ingress_changes(current, state))

    # Complete independent restorations before waiting on any rollout. A failed
    # web rollout must not prevent restoring the previous Core image or limits.
    rollout_checks = []
    if changed['web']:
        try:
            run(['kubectl', '-n', NS, 'rollout', 'restart', 'deployment/kalisec-web'])
            rollout_checks.append(('Portal', 'kalisec-web'))
        except (OSError, subprocess.CalledProcessError) as error:
            failures.append('Portal restart: ' + _error_description(error))
    if changed['core']:
        rollout_checks.append(('Core', 'aegis-core'))
    for label, name in rollout_checks:
        try:
            run(['kubectl', '-n', NS, 'rollout', 'status', 'deployment/' + name, '--timeout=300s'])
        except (OSError, subprocess.CalledProcessError) as error:
            failures.append(label + ' rollout: ' + _error_description(error))
    if failures:
        print('Rollback restored the fields it could safely own; attention is required:', file=sys.stderr)
        for failure in failures:
            print('- ' + failure, file=sys.stderr)
        print('Imported graphs and evidence and additive database schema were retained.', file=sys.stderr)
        return 1
    print('Previous application fields restored. Imported graphs and evidence and additive schema were retained.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
