"""Add private PDF intake to the exact Stage19 base; preserve other live fields.

Only the Core image, portal app.js and dedicated ownership annotations change.
The additive PDF schema is retained on application rollback. Imported documents
are never used by checks.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from decimal import Decimal

NS, DATA_NS = "kalisec-core", "kalisec-data"
BASE_IMAGE = "localhost/aegis/core:stage19-assessment-context-v1"
NEW_IMAGE = "localhost/aegis/core:stage19-private-pdf-v2"
NODE = "lts-worker-02.ad.ashalholding.com"
BUILDER = "kalil-stage19-private-pdf-v2-builder"
STAGE19_MARKER = "/* KALIL_ASSESSMENT_CONTEXT_V1"
STAGE19_SHA = "6dc1304157444639169e470eef80a0eb635b249961c97b65690aa474cd7e40a4"
PDF_MARKER = "/* KALIL_PDF_LIBRARY_V2"
PDF_SHA = "227e58dc4e48c025926cbed88fc443b08bcc3ec4559018e7f1d9fa96082148d2"
WHEEL_NAME = "pypdf-7.4.1-py3-none-any.whl"
WHEEL_SHA = "0704ea479dc0c794e559dfc90fa0855abf13b92dc3a8c67ceef09b77b822391a"
SENTINEL = "KALISEC_PDF_PREFLIGHT_V2:"
MARKER = "kalisec.io/private-pdf-release"
MARKER_PATH = "/metadata/annotations/kalisec.io~1private-pdf-release"
METADATA_SQL = """SELECT json_build_object(
 'documents',to_regclass('knowledge.private_report_documents') IS NOT NULL,
 'pages',to_regclass('knowledge.private_report_pages') IS NOT NULL,
 'guard',to_regprocedure('knowledge.guard_private_report_content()') IS NOT NULL,
 'indexes',EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='knowledge' AND c.relname IN ('idx_private_report_documents_owner_group',
       'idx_private_report_pages_owner','idx_private_report_pages_search')),
 'migration',EXISTS(SELECT 1 FROM platform.schema_migrations WHERE version='V005__private_report_library'))::text;"""
VERIFY_SQL = """DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='aegis_runtime' AND NOT rolsuper AND NOT rolbypassrls)
 THEN RAISE EXCEPTION 'Restricted runtime role is required'; END IF;
 IF (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='knowledge' AND c.relname IN ('private_report_documents','private_report_pages')
   AND c.relrowsecurity AND c.relforcerowsecurity
   AND has_table_privilege('aegis_runtime',c.oid,'SELECT')
   AND has_table_privilege('aegis_runtime',c.oid,'INSERT')
   AND NOT has_table_privilege('aegis_runtime',c.oid,'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')) <> 2
 THEN RAISE EXCEPTION 'Private report row security or runtime grants are invalid'; END IF;
 IF (SELECT count(*) FROM pg_policies WHERE schemaname='knowledge'
   AND tablename IN ('private_report_documents','private_report_pages')
   AND policyname='private_report_owner') <> 2
 THEN RAISE EXCEPTION 'Private report owner policies are missing'; END IF;
 IF NOT has_schema_privilege('aegis_runtime','knowledge','USAGE')
   OR NOT has_column_privilege('aegis_runtime','knowledge.private_report_documents','review_state','UPDATE')
   OR NOT has_column_privilege('aegis_runtime','knowledge.private_report_documents','review_notes','UPDATE')
   OR NOT has_column_privilege('aegis_runtime','knowledge.private_report_documents','reviewed_at','UPDATE')
   OR NOT has_column_privilege('aegis_runtime','knowledge.private_report_documents','updated_at','UPDATE')
   OR EXISTS(SELECT 1 FROM pg_attribute WHERE attrelid='knowledge.private_report_documents'::regclass
       AND attnum>0 AND NOT attisdropped AND attname NOT IN ('review_state','review_notes','reviewed_at','updated_at')
       AND has_column_privilege('aegis_runtime',attrelid,attnum,'UPDATE'))
   OR has_any_column_privilege('aegis_runtime','knowledge.private_report_pages','UPDATE')
 THEN RAISE EXCEPTION 'Private report column grants are invalid'; END IF;
END $$;"""
PROBE = r'''import contextlib, importlib.util, io, json, re, sys, tempfile
result = {"ok": False, "phase": "python"}
installed = __INSTALLED__
try:
    if sys.version_info < (3, 10): raise ValueError()
    result["phase"] = "app_import"
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        from app import app, scoped_connection
        import ai_reasoner
    result["phase"] = "database_role"
    with scoped_connection("00000000-0000-0000-0000-000000000000") as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='10000'")
            cur.execute("SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")
            role = cur.fetchone()
            if role:
                result.update(effective_role=role[0], rolsuper=role[1], rolbypassrls=role[2])
            if not role or role[0] != "aegis_runtime" or role[1] or role[2]: raise ValueError()
            result["phase"] = "database_metadata"
            cur.execute("SELECT to_regclass('knowledge.private_report_documents') IS NOT NULL, to_regclass('knowledge.private_report_pages') IS NOT NULL")
            tables = cur.fetchone()
            result["pdf_tables"] = dict(zip(('documents', 'pages'), tables or ()))
            if tables is None or tuple(tables) != (installed, installed): raise ValueError()
    result["phase"] = "inherited_routes"
    paths = {r.path for r in app.routes}
    required = {'/api/source-code/uploads', '/api/source-code/connectors',
        '/api/code-explorer/snapshots', '/api/code-explorer/snapshots/{snapshot_id}/explain',
        '/api/assessment-context/capabilities'}
    if not required <= paths or ai_reasoner.OUTPUT_CONTRACT != 'fixed-operation-keys-v5': raise ValueError()
    if not hasattr(app.state, 'source_intake_repository') or not hasattr(app.state, 'assessment_context_repository'): raise ValueError()
    result["inherited_routes"] = True
    result["phase"] = "pdf_presence"
    present = [importlib.util.find_spec(name) is not None for name in ('report_library', 'pdf_worker', 'pypdf')]
    result["pdf_modules"] = all(present)
    pdf_paths = {p for p in paths if p.startswith('/api/report-library/')}
    result["pdf_routes"] = bool(pdf_paths)
    if installed:
        if not all(present) or not {'/api/report-library/documents', '/api/report-library/search'} <= pdf_paths: raise ValueError()
        import pypdf
        if pypdf.__version__ != '7.4.1': raise ValueError()
    elif any(present) or pdf_paths:
        raise ValueError()
    result["phase"] = "temporary_file"
    with tempfile.TemporaryFile() as handle:
        value = b'kalisec-private-pdf-preflight'
        handle.write(value); handle.flush(); handle.seek(0)
        if handle.read() != value: raise ValueError()
    result.update(tmp_ok=True, ok=True, phase="complete")
except Exception as error:
    result["class"] = type(error).__name__
    code = getattr(error, 'sqlstate', None) or getattr(error, 'pgcode', None)
    if isinstance(code, str) and re.fullmatch(r'[A-Z0-9]{5}', code): result['sqlstate'] = code
print('KALISEC_PDF_PREFLIGHT_V2:' + json.dumps(result, separators=(',', ':')))
'''


def run(args, data=None, capture=False, timeout=90):
    return subprocess.run(args, input=data, check=True, timeout=timeout, stderr=subprocess.PIPE,
                          stdout=subprocess.PIPE if capture else None).stdout


def describe(error):
    if isinstance(error, subprocess.CalledProcessError): return "command exit " + str(error.returncode)
    if isinstance(error, RuntimeError): return str(error)
    return type(error).__name__


def get(kind, name, namespace=NS):
    return json.loads(run(["kubectl", "--request-timeout=30s", "-n", namespace, "get", kind, name, "-o", "json"], capture=True, timeout=40))


def patch(kind, name, current, operations):
    body = [{"op": "test", "path": "/metadata/resourceVersion", "value": current["metadata"]["resourceVersion"]}] + operations
    run(["kubectl", "--request-timeout=30s", "-n", NS, "patch", kind, name, "--type=json", "--patch-file=/dev/stdin"], json.dumps(body).encode(), timeout=40)


def owned_operations(current, operations, token):
    if MARKER in current['metadata'].get('annotations', {}):
        raise RuntimeError("A PDF release ownership marker already exists; inspect the prior installation")
    result = list(operations)
    if 'annotations' not in current['metadata']:
        result.append({'op': 'add', 'path': '/metadata/annotations', 'value': {}})
    return result + [{'op': 'add', 'path': MARKER_PATH, 'value': token}]


def quantity_bytes(value):
    match = re.fullmatch(r"([+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)([KMGTPE]i|[numkKMGTPE]?)", str(value))
    if not match: raise RuntimeError("Unsupported or missing Core memory quantity")
    amount, suffix = match.groups()
    scales = {"": 1, "n": Decimal('0.000000001'), "u": Decimal('0.000001'), "m": Decimal('0.001'),
              "k": 1000, "K": 1000, **{x: 1000**i for i, x in enumerate('MGTPE', 2)},
              **{x+'i': 1024**i for i, x in enumerate('KMGTPE', 1)}}
    return Decimal(amount) * scales[suffix]


def validate_core(core, expected=BASE_IMAGE):
    spec, pod = core['spec'], core['spec']['template']['spec']
    matches = [(i, c) for i, c in enumerate(pod['containers']) if c['name'] == 'core']
    if len(matches) != 1 or matches[0][1]['image'] != expected:
        raise RuntimeError("This forward upgrade requires the exact Stage19 assessment-context Core image")
    index, container = matches[0]
    if spec.get('replicas', 1) != 1 or pod.get('nodeSelector', {}).get('kubernetes.io/hostname') != NODE:
        raise RuntimeError("The existing single Core replica on Worker02 is required")
    if container.get('imagePullPolicy') == 'Always' or container.get('securityContext', {}).get('readOnlyRootFilesystem') is not True:
        raise RuntimeError("Existing local-image policy and read-only Core root filesystem are required")
    for value in container.get('env', []):
        if value.get('name') in ('WEB_CONCURRENCY', 'UVICORN_WORKERS') and value.get('value') != '1':
            raise RuntimeError("Only one Core process is supported")
    args = container.get('command', []) + container.get('args', [])
    for i, arg in enumerate(args):
        if ((arg.startswith('--workers=') and arg != '--workers=1') or
                (arg == '--workers' and (i+1 == len(args) or args[i+1] != '1'))):
            raise RuntimeError("Only one Core process is supported")
    resources = container.get('resources', {})
    request = quantity_bytes(resources.get('requests', {}).get('memory'))
    limit = quantity_bytes(resources.get('limits', {}).get('memory'))
    if request < 512*1024**2 or limit < max(request, 2*1024**3):
        raise RuntimeError("Existing Core memory request of at least 512Mi and limit of at least 2Gi are required")
    return index


def unchanged_core(original, current, expected=BASE_IMAGE):
    validate_core(current, expected)
    template = json.loads(json.dumps(original['spec']['template']))
    index = next(i for i, c in enumerate(template['spec']['containers']) if c['name'] == 'core')
    template['spec']['containers'][index]['image'] = expected
    if current['metadata']['uid'] != original['metadata']['uid'] or current['spec']['template'] != template:
        raise RuntimeError("Core configuration changed independently; no replacement of its configuration was attempted")


def web_with_overlay(web, overlay):
    if MARKER in web['metadata'].get('annotations', {}):
        raise RuntimeError("A PDF portal ownership marker already exists; inspect the prior installation")
    old = web.get('data', {}).get('app.js', '')
    if not all(s in old for s in ('function renderKnowledge(', 'function api(', 'X-Kalisec-Request', 'function route(')):
        raise RuntimeError("Expected portal knowledge, navigation and authentication helpers are missing")
    for marker in ('/* KALIL_CODE_EXPLORER_V1', '/* KALIL_SOURCE_INTAKE_V1', STAGE19_MARKER):
        if old.count(marker) != 1: raise RuntimeError("Expected Code Explorer, Source Code and Stage19 overlays exactly once")
    if any(s in old for s in ('KALIL_PDF_LIBRARY_V1', 'KALIL_PDF_LIBRARY_V2', '(function klPdfInstall()')):
        raise RuntimeError("A private PDF overlay is already present; inspect the existing installation")
    if hashlib.sha256(old[old.index(STAGE19_MARKER):].strip().encode()).hexdigest() != STAGE19_SHA:
        raise RuntimeError("The Stage19 portal overlay differs from the verified release")
    if overlay.count(PDF_MARKER) != 1 or overlay.count('(function klPdfInstall()') != 1 or hashlib.sha256(overlay.encode()).hexdigest() != PDF_SHA:
        raise RuntimeError("The reviewed private PDF overlay is missing")
    new = old + '\n\n' + overlay + '\n'
    size = sum(len(k.encode())+len(v.encode()) for k, v in web.get('data', {}).items())
    size += sum(len(k.encode())+len(base64.b64decode(v, validate=True)) for k, v in web.get('binaryData', {}).items())
    if size + len(new.encode())-len(old.encode()) > 850000:
        raise RuntimeError("Portal ConfigMap data would exceed the installer budget")
    return old, new


def validate_ingress(ingress):
    if not any(p.get('path') == '/api' for r in ingress['spec'].get('rules', []) for p in r.get('http', {}).get('paths', [])):
        raise RuntimeError("Expected /api Ingress route is missing")
    value = ingress['metadata'].get('annotations', {}).get('nginx.ingress.kubernetes.io/proxy-body-size', '')
    match = re.fullmatch(r'(\d+)([kKmMgG]?)', value)
    if not match: raise RuntimeError("Expected the existing explicit Stage18 upload limit")
    number, suffix = match.groups()
    size = int(number) * {'': 1, 'k': 1024, 'm': 1024**2, 'g': 1024**3}[suffix.lower()]
    if size and size < 16*1024**2: raise RuntimeError("Existing /api upload limit must allow at least 16MiB; it was not changed")


def probe(installed=False):
    raw = run(['kubectl', '--request-timeout=90s', '-n', NS, 'exec', '-i', 'deployment/aegis-core', '-c', 'core', '--', 'python', '-'],
              PROBE.replace('__INSTALLED__', repr(installed)).encode(), capture=True, timeout=100)
    lines = raw.decode('utf-8', 'replace').splitlines()
    if not lines or not lines[-1].startswith(SENTINEL): raise RuntimeError("Core probe did not return its structured status")
    result = json.loads(lines[-1][len(SENTINEL):])
    if not isinstance(result, dict) or type(result.get('ok')) is not bool: raise RuntimeError("Invalid Core probe status")
    safe = {k: result[k] for k in ('ok', 'phase', 'class', 'sqlstate', 'effective_role', 'rolsuper', 'rolbypassrls', 'pdf_tables', 'inherited_routes', 'pdf_modules', 'pdf_routes', 'tmp_ok') if k in result}
    print('Core check: ' + json.dumps(safe, separators=(',', ':')), flush=True)
    if not result['ok']: raise RuntimeError("Core prerequisites failed; review the structured phase above")
    return result


def psql(primary, sql, capture=False):
    return run(['kubectl', '--request-timeout=90s', '-n', DATA_NS, 'exec', '-i', primary, '-c', 'postgres', '--',
                'psql', '-U', 'postgres', '-d', 'kalisec', '-X', '-q', '-A', '-t', '-v', 'ON_ERROR_STOP=1'], sql.encode(), capture=capture, timeout=100)


def metadata_absent(primary):
    state = json.loads(psql(primary, METADATA_SQL, capture=True))
    if set(state) != {'documents', 'pages', 'guard', 'indexes', 'migration'} or any(type(v) is not bool or v for v in state.values()):
        raise RuntimeError("PDF database objects or migration metadata already exist; partial installations require review")


def migrate(primary, source):
    metadata_absent(primary)
    sql = source.read_text()
    if sql.count('BEGIN;') != 1 or sql.count('COMMIT;') != 1: raise RuntimeError("Unexpected PDF migration transaction layout")
    guard = """SET LOCAL statement_timeout='60000'; SET LOCAL lock_timeout='10000';
DO $$ BEGIN
 IF to_regclass('knowledge.private_report_documents') IS NOT NULL OR to_regclass('knowledge.private_report_pages') IS NOT NULL
 OR to_regprocedure('knowledge.guard_private_report_content()') IS NOT NULL
 OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='knowledge'
   AND c.relname IN ('idx_private_report_documents_owner_group','idx_private_report_pages_owner','idx_private_report_pages_search'))
 OR EXISTS(SELECT 1 FROM platform.schema_migrations WHERE version='V005__private_report_library')
 THEN RAISE EXCEPTION 'PDF database state changed before migration'; END IF;
END $$;"""
    sql = sql.replace('BEGIN;', 'BEGIN;\n' + guard, 1).replace('COMMIT;', VERIFY_SQL + '\nCOMMIT;', 1)
    psql(primary, sql)


def verify_wheel(package):
    lock = json.loads((package/'pdf_library/dependency-lock.json').read_text())
    if any(lock.get(k) != v for k, v in {'version': '7.4.1', 'filename': WHEEL_NAME, 'sha256': WHEEL_SHA, 'requires_python': '>=3.10'}.items()):
        raise RuntimeError("Unexpected PDF dependency lock")
    wheel = package/'wheels'/WHEEL_NAME
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != WHEEL_SHA: raise RuntimeError("Pinned local PDF wheel hash mismatch")
    if (package/'pdf_library/requirements-pdf.txt').read_text().strip() != 'pypdf==7.4.1 --hash=sha256:' + WHEEL_SHA:
        raise RuntimeError("Unexpected PDF dependency requirements")
    return wheel


def builder_manifest():
    return {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': BUILDER, 'namespace': NS, 'labels': {'app': 'aegis-image-builder'}},
        'spec': {'restartPolicy': 'Never', 'nodeSelector': {'kubernetes.io/hostname': NODE}, 'automountServiceAccountToken': False,
        'containers': [{'name': 'dind', 'image': 'docker:27-dind', 'imagePullPolicy': 'Never',
            'args': ['--storage-driver=vfs', '--host=unix:///var/run/docker.sock', '--tls=false'], 'securityContext': {'privileged': True},
            'resources': {'requests': {'cpu': '500m', 'memory': '1Gi'}, 'limits': {'cpu': '4', 'memory': '4Gi'}},
            'volumeMounts': [{'name': 'host-containerd', 'mountPath': '/host-containerd.sock'}]}],
        'volumes': [{'name': 'host-containerd', 'hostPath': {'path': '/run/k3s/containerd/containerd.sock', 'type': 'Socket'}}]}}


def rollout(name):
    run(['kubectl', '-n', NS, 'rollout', 'status', 'deployment/'+name, '--timeout=300s'], timeout=330)


def drain(integration):
    run(['kubectl', '--request-timeout=17m', '-n', NS, 'exec', '-i', 'deployment/aegis-core', '-c', 'core', '--', 'python', '-u', '-'],
        (integration/'wait_for_work.py').read_bytes(), timeout=1030)


def write_private(path, content):
    with path.open('x', encoding='utf-8') as handle: handle.write(content)
    path.chmod(0o600)


def save_backup(backup, integration, core, web, old, new):
    backup.mkdir(parents=True, exist_ok=False, mode=0o700)
    state = {'old_image': BASE_IMAGE, 'new_image': NEW_IMAGE, 'core_uid': core['metadata']['uid'], 'web_uid': web['metadata']['uid'],
             'old_web_sha256': hashlib.sha256(old.encode()).hexdigest(), 'new_web_sha256': hashlib.sha256(new.encode()).hexdigest(),
             'release_uuid': uuid.uuid4().hex, 'migration_attempted': False, 'migration_applied': False}
    for name, value in (('core.json', core), ('web.json', web), ('rollback-state.json', state)):
        write_private(backup/name, json.dumps(value, indent=2))
    write_private(backup/'app.js', old)
    for name in ('rollback_private_pdf.py', 'wait_for_work.py'): write_private(backup/name, (integration/name).read_text())
    write_private(backup/'ROLLBACK.sh', '#!/usr/bin/env bash\nset -euo pipefail\nTASK_BACKUP_DIR=$(cd -- "$(dirname -- "$0")" && pwd)\nexec python3 "$TASK_BACKUP_DIR/rollback_private_pdf.py" "$TASK_BACKUP_DIR"\n')
    (backup/'ROLLBACK.sh').chmod(0o700)
    return state


def save_state(backup, state):
    write_private(backup/'rollback-state.pending.json', json.dumps(state, indent=2))
    (backup/'rollback-state.pending.json').replace(backup/'rollback-state.json')


def main(package=None, backup=None):
    package, backup = (Path(p).resolve() for p in ((package, backup) if package is not None else sys.argv[1:]))
    integration = package/'integration'
    for command in ('kubectl', 'python3'):
        if not shutil.which(command): raise RuntimeError('Missing command: ' + command)
    original = get('deployment', 'aegis-core'); validate_core(original)
    if MARKER in original['metadata'].get('annotations', {}):
        raise RuntimeError("A PDF Core ownership marker already exists; inspect the prior installation")
    for name in ('aegis-core', 'kalisec-web'): rollout(name)
    web = get('configmap', 'kalisec-web-html')
    overlay = (package/'pdf_library/report_library.js').read_text()
    old, new = web_with_overlay(web, overlay)
    validate_ingress(get('ingress', 'aegis-core'))
    wheel = verify_wheel(package)
    if run(['kubectl', '-n', NS, 'get', 'pod', BUILDER, '--ignore-not-found', '-o', 'name'], capture=True).strip():
        raise RuntimeError('The PDF builder pod already exists; no deployment attempted')
    probe()
    primary = get('cluster', 'kalisec-pg', DATA_NS)['status']['currentPrimary']
    metadata_absent(primary)
    state = save_backup(backup, integration, original, web, old, new)
    print('Private backup and rollback: ' + str(backup/'ROLLBACK.sh'), flush=True)
    created = live_changed = False
    try:
        with tempfile.TemporaryDirectory(prefix='build-', dir=backup) as workspace:
            build = Path(workspace)
            for name in ('report_library.py', 'pdf_worker.py', 'requirements-pdf.txt'): shutil.copyfile(package/'pdf_library'/name, build/name)
            for name in ('patch_app.py', 'smoke_private_pdf.py'): shutil.copyfile(integration/name, build/name)
            shutil.copyfile(wheel, build/WHEEL_NAME)
            shutil.copyfile(package/'samples/sample-assessment.pdf', build/'sample-assessment.pdf')
            (build/'Dockerfile').write_text(f'''FROM {BASE_IMAGE}
USER 0:0
COPY {WHEEL_NAME} requirements-pdf.txt /tmp/pdf-wheels/
RUN python -m pip install --no-index --no-deps --require-hashes --no-cache-dir --find-links=/tmp/pdf-wheels -r /tmp/pdf-wheels/requirements-pdf.txt && rm -rf /tmp/pdf-wheels
COPY --chown=999:999 report_library.py pdf_worker.py patch_app.py smoke_private_pdf.py sample-assessment.pdf /app/
RUN python /app/patch_app.py && python -m py_compile /app/report_library.py /app/pdf_worker.py /app/app.py && rm /app/patch_app.py
USER 999:999
''')
            print('Building the private PDF image offline from current Stage19...', flush=True)
            run(['kubectl', '-n', NS, 'create', '-f', '-'], json.dumps(builder_manifest()).encode()); created = True
            run(['kubectl', '-n', NS, 'wait', '--for=condition=Ready', 'pod/'+BUILDER, '--timeout=240s'], timeout=270)
            prefix = ['kubectl', '--request-timeout=10m', '-n', NS, 'exec', BUILDER, '-c', 'dind', '--']
            for _ in range(40):
                try:
                    run(prefix+['docker', 'info'], capture=True, timeout=15); break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired): time.sleep(3)
            else: raise RuntimeError('Docker builder did not become ready')
            run(prefix+['ctr', '--address', '/host-containerd.sock', '-n', 'k8s.io', 'images', 'export', '/tmp/base.tar', BASE_IMAGE], timeout=630)
            run(prefix+['docker', 'load', '-i', '/tmp/base.tar'], timeout=630)
            run(prefix+['mkdir', '-p', '/workspace'])
            for path in build.iterdir(): run(['kubectl', '-n', NS, 'cp', '-c', 'dind', str(path), BUILDER+':/workspace/'+path.name], timeout=120)
            run(['kubectl', '--request-timeout=30m', '-n', NS, 'exec', BUILDER, '-c', 'dind', '--', 'docker', 'build', '--network=none', '--pull=false', '-t', NEW_IMAGE, '/workspace'], timeout=1830)
            run(prefix+['docker', 'run', '--rm', '--network=none', '--entrypoint', 'python', NEW_IMAGE, '/app/smoke_private_pdf.py'], timeout=180)
            run(prefix+['docker', 'save', '-o', '/tmp/private-pdf.tar', NEW_IMAGE], timeout=630)
            run(prefix+['ctr', '--address', '/host-containerd.sock', '-n', 'k8s.io', 'images', 'import', '/tmp/private-pdf.tar'], timeout=630)
        print('Pause new planner, source, evidence and PDF work until rollout finishes.', flush=True)
        drain(integration)
        core = get('deployment', 'aegis-core'); unchanged_core(original, core)
        current_web = get('configmap', 'kalisec-web-html')
        if current_web['metadata']['uid'] != web['metadata']['uid'] or current_web.get('data', {}).get('app.js') != old:
            raise RuntimeError('Portal changed during the build; no overlay applied')
        validate_ingress(get('ingress', 'aegis-core')); probe()
        primary = get('cluster', 'kalisec-pg', DATA_NS)['status']['currentPrimary']
        print('Applying the additive private PDF schema and verifying grants...', flush=True)
        state['migration_attempted'] = True; save_state(backup, state)
        migrate(primary, package/'pdf_library/V005__private_report_library.sql')
        state['migration_applied'] = True
        save_state(backup, state)
        core = get('deployment', 'aegis-core'); unchanged_core(original, core)
        index = validate_core(core)
        live_changed = True
        patch('deployment', 'aegis-core', core, owned_operations(core, [
            {'op': 'test', 'path': f'/spec/template/spec/containers/{index}/name', 'value': 'core'},
            {'op': 'test', 'path': f'/spec/template/spec/containers/{index}/image', 'value': BASE_IMAGE},
            {'op': 'replace', 'path': f'/spec/template/spec/containers/{index}/image', 'value': NEW_IMAGE}], state['release_uuid']))
        rollout('aegis-core')
        deployed = get('deployment', 'aegis-core')
        unchanged_core(original, deployed, NEW_IMAGE)
        if deployed['metadata'].get('annotations', {}).get(MARKER) != state['release_uuid']:
            raise RuntimeError("Core PDF release ownership changed during rollout")
        probe(installed=True); psql(primary, VERIFY_SQL)
        current_web = get('configmap', 'kalisec-web-html')
        if current_web['metadata']['uid'] != web['metadata']['uid'] or current_web.get('data', {}).get('app.js') != old:
            raise RuntimeError('Portal changed during rollout; no overlay overwrite attempted')
        web_with_overlay(current_web, overlay)
        patch('configmap', 'kalisec-web-html', current_web, owned_operations(current_web, [
            {'op': 'test', 'path': '/data/app.js', 'value': old}, {'op': 'replace', 'path': '/data/app.js', 'value': new}], state['release_uuid']))
        run(['kubectl', '-n', NS, 'rollout', 'restart', 'deployment/kalisec-web'])
        rollout('kalisec-web')
        final_web = get('configmap', 'kalisec-web-html')
        if (final_web['metadata']['uid'] != state['web_uid'] or
                final_web['metadata'].get('annotations', {}).get(MARKER) != state['release_uuid'] or
                hashlib.sha256(final_web.get('data', {}).get('app.js', '').encode()).hexdigest() != state['new_web_sha256']):
            raise RuntimeError('Portal PDF release ownership or content changed during rollout')
        live_changed = False
        print('Private PDF intake deployed. Source Code, Code Explorer, Assessment Evidence and the v5 planner were retained.')
        print('Hard-refresh Knowledge Base and run the supplied fictional PDF acceptance check.')
        print('Rollback: ' + str(backup/'ROLLBACK.sh'))
    except BaseException:
        if live_changed:
            print('Deployment interrupted; restoring only owned application fields.', file=sys.stderr)
            try: run([sys.executable, str(backup/'rollback_private_pdf.py'), str(backup), '--recovery'], timeout=720)
            except Exception: print('Automatic recovery needs attention: ' + str(backup/'ROLLBACK.sh'), file=sys.stderr)
        if state['migration_attempted']:
            print('Any committed PDF schema was retained. Review the backup before retrying this installer.', file=sys.stderr)
        raise
    finally:
        if created:
            try: run(['kubectl', '--request-timeout=20s', '-n', NS, 'delete', 'pod', BUILDER, '--ignore-not-found', '--wait=false'], capture=True, timeout=30)
            except Exception: print('Temporary PDF builder cleanup requires review.', file=sys.stderr)


if __name__ == '__main__':
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try: main()
    except (Exception, KeyboardInterrupt) as error:
        print('Private PDF deployment stopped: ' + describe(error), file=sys.stderr)
        sys.exit(1)
