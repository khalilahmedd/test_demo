import base64
import copy
import hashlib
import io
import json
import os
import sys
import types
import unittest
import zipfile
from contextlib import contextmanager
from datetime import datetime,timezone
from unittest.mock import MagicMock,patch

from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from source_intake import source_intake as si
from source_intake.analyzer import analyze_archive

ORG='10000000-0000-4000-8000-000000000001'
APP='20000000-0000-4000-8000-000000000001'
ASSESSMENT='30000000-0000-4000-8000-000000000001'
SNAPSHOT='40000000-0000-4000-8000-000000000001'
CAPTURE='50000000-0000-4000-8000-000000000001'
NOW=datetime(2026,12,18,tzinfo=timezone.utc)
CONFIG={'id':'app','label':'Sample','base_url':'https://gitlab.example.internal','project_id':1,
        'token_file':'/etc/kalisec-source-secrets/app.token','ca_file':None}


def fixture_archive(text='def hello():\r\n    return "ready"\r\n'):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as z:z.writestr(zipfile.ZipInfo('src/app.py',(2026,12,18,17,0,0)),text)
    return stream.getvalue()


def fixture_analysis():
    archive=fixture_archive()
    revision='archive:sha256:'+hashlib.sha256(archive).hexdigest()
    return analyze_archive(archive,'Sample',revision,'Sample',NOW.isoformat())


class ValidationTests(unittest.TestCase):
    def rejected(self,fn,code):
        with self.assertRaises(HTTPException) as caught:fn()
        self.assertEqual(caught.exception.detail,code)

    def test_gitlab_payload_cannot_supply_url_token_or_command(self):
        payload={'application_id':APP,'connector_id':'app','ref':'release/main','subpath':'src'}
        valid=si.validate_gitlab(payload,{'app':CONFIG})
        self.assertEqual(valid['connector_fingerprint'],si.connector_fingerprint(CONFIG))
        for key in ['token','url','command']:
            self.rejected(lambda:si.validate_gitlab({**payload,key:'untrusted'}, {'app':CONFIG}),'SOURCE_REQUEST_INVALID')
        self.rejected(lambda:si.validate_gitlab({**payload,'connector_id':'unknown'},{'app':CONFIG}),'SOURCE_CONNECTOR_NOT_FOUND')

    def test_connector_target_change_changes_fingerprint_but_secret_rotation_does_not(self):
        original=si.connector_fingerprint(CONFIG)
        self.assertEqual(original,si.connector_fingerprint({**CONFIG,'token_file':'/etc/kalisec-source-secrets/new.token','ca_file':'/etc/kalisec-source/new.crt'}))
        self.assertNotEqual(original,si.connector_fingerprint({**CONFIG,'project_id':2}))
        self.assertNotEqual(original,si.connector_fingerprint({**CONFIG,'base_url':'https://other.example.internal'}))

    def test_upload_exact_bytes_and_reject_bad_encoding_or_non_zip(self):
        archive=fixture_archive()
        payload={'application_id':APP,'label':'Sample','subpath':'','archive_base64':base64.b64encode(archive).decode()}
        self.assertEqual(si.validate_upload(payload)['archive'],archive)
        for encoded in ['invalid!','Zm9v','']:
            with self.assertRaises(HTTPException):si.validate_upload({**payload,'archive_base64':encoded})
        self.rejected(lambda:si.validate_upload({**payload,'subpath':'../src'}),'SOURCE_SUBPATH_INVALID')

    def test_child_result_preserves_digest_newlines_and_identity(self):
        value=fixture_analysis()
        si.validate_analysis(value,application='Sample',revision=value['snapshot']['source']['revision'],label='Sample')
        damaged=copy.deepcopy(value);damaged['files'][0]['text']=damaged['files'][0]['text'].replace('\r\n','\n')
        self.rejected(lambda:si.validate_analysis(damaged,application='Sample',revision=value['snapshot']['source']['revision'],label='Sample'),'SOURCE_ANALYSIS_INVALID')
        self.rejected(lambda:si.validate_analysis(value,application='Different',revision=value['snapshot']['source']['revision'],label='Sample'),'SOURCE_ANALYSIS_INVALID')

    def test_empty_file_and_unicode_separator_are_valid_source_lines(self):
        for text in ['', 'x="a\u2028b"\n']:
            value=analyze_archive(fixture_archive(text),'Sample','r','Sample',NOW.isoformat())
            si.validate_analysis(value,application='Sample',revision='r',label='Sample')

    def test_graph_location_symbol_and_coverage_match_captured_bytes(self):
        original=fixture_analysis()
        mutations=[lambda v:v['snapshot']['nodes'][0].update(end_line=99),
                   lambda v:v['snapshot']['nodes'][1].update(line=2),
                   lambda v:v.update(coverage={'unrelated':'data'})]
        for mutate in mutations:
            value=copy.deepcopy(original);mutate(value)
            self.rejected(lambda:si.validate_analysis(value,application='Sample',revision=original['snapshot']['source']['revision'],label='Sample'),'SOURCE_ANALYSIS_INVALID')


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.cur=MagicMock();self.conn=MagicMock()
        self.conn.cursor.return_value.__enter__.return_value=self.cur
        self.scopes=[]
        @contextmanager
        def scoped(org):
            self.scopes.append(org)
            yield self.conn
        self.role,self.audit=MagicMock(),MagicMock()
        self.repo=si.SourceRepository(scoped,self.role,self.audit)

    def test_owner_scope_and_fixed_database_error(self):
        self.cur.fetchall.return_value=[]
        self.assertEqual(self.repo.list_jobs(ORG,'alice'),{'jobs':[],'truncated':False})
        self.role.assert_called_once_with(self.conn,ORG,'alice',write=False)
        self.assertIn("kalisec.code_subject",self.cur.execute.call_args_list[0].args[0])
        self.assertIn("set_config('statement_timeout','60000',true)",self.cur.execute.call_args_list[0].args[0])
        self.assertIn("set_config('lock_timeout','10000',true)",self.cur.execute.call_args_list[0].args[0])
        self.cur.execute.side_effect=RuntimeError('private-code-token')
        with self.assertRaises(HTTPException) as caught:self.repo.list_jobs(ORG,'alice')
        self.assertEqual(caught.exception.detail,'SOURCE_STORAGE_UNAVAILABLE')

    def test_job_capacity_checked_before_insert(self):
        self.cur.fetchone.side_effect=[(ASSESSMENT,'Sample'),(2,)]
        with self.assertRaises(HTTPException) as caught:
            self.repo.enqueue_upload(ORG,'alice',{'application_id':APP,'label':'Sample','subpath':'','archive_base64':base64.b64encode(fixture_archive()).decode()})
        self.assertEqual(caught.exception.detail,'SOURCE_JOB_LIMIT')
        self.assertFalse(any('INSERT INTO' in call.args[0] for call in self.cur.execute.call_args_list))

    def test_source_context_selects_only_node_file_and_no_other_capture(self):
        value=fixture_analysis();file=value['files'][0]
        self.cur.fetchone.side_effect=[(value['snapshot'],),(CAPTURE,)]
        self.cur.fetchall.return_value=[(file['id'],file['path'],file['sha256'],file['language'],file['line_count'],file['size_bytes'],file['symbols'],file['text'])]
        ranges=self.repo.source_context(ORG,'alice',SNAPSHOT,file['id'],'Explain hello')
        self.assertTrue(ranges)
        self.assertEqual(ranges[0]['file_sha256'],file['sha256'])
        last=self.cur.execute.call_args_list[-1].args
        self.assertIn('path=%s',last[0]);self.assertEqual(last[1],(ORG,'alice',CAPTURE,file['path']))

    def test_ordinary_import_without_captured_source_returns_empty(self):
        value=fixture_analysis()
        self.cur.fetchone.side_effect=[(value['snapshot'],),None]
        self.assertEqual(self.repo.source_context(ORG,'alice',SNAPSHOT,value['files'][0]['id'],'Explain'),[])

    def test_complete_job_writes_graph_files_and_success_in_one_scope(self):
        value=fixture_analysis()
        revision=value['snapshot']['source']['revision'];sha=revision.rsplit(':',1)[1]
        job={'id':'j','worker_token':'t','application_id':APP,'assessment_id':ASSESSMENT,
             'application_name':'Sample','kind':'zip','connector_id':None,'requested_ref':None,'subpath':'','label':'Sample'}
        self.cur.fetchone.side_effect=[('j',),(0,),('j',)]
        result=self.repo.complete_job(ORG,'alice',job,revision,sha,value)
        self.assertEqual(self.scopes,[ORG])
        sql=[call.args[0] for call in self.cur.execute.call_args_list]
        self.assertTrue(any('INSERT INTO architecture.snapshots' in q for q in sql))
        self.assertTrue(any('INSERT INTO source_intake.files' in q for q in sql))
        self.assertIn("status='succeeded'",sql[-1])
        self.assertEqual(set(result),{'capture_id','snapshot_id'})

    def test_capture_file_metadata_does_not_contain_source(self):
        value=fixture_analysis();file=value['files'][0]
        self.cur.fetchone.return_value=(CAPTURE,APP,'Sample',ASSESSMENT,SNAPSHOT,'zip',None,None,'revision','Sample','a'*64,1,file['size_bytes'],'src',NOW,value['coverage'])
        self.cur.fetchall.return_value=[(file['id'],file['path'],file['sha256'],file['language'],file['line_count'],file['size_bytes'],file['symbols'])]
        result=self.repo.capture_detail(ORG,'alice',CAPTURE)
        self.assertNotIn('text',result['files'][0])
        self.assertEqual(result['capture']['subpath'],'src')
        self.assertEqual(result['coverage'],value['coverage'])


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.fake=types.ModuleType('app')
        self.fake.scoped_connection=MagicMock();self.fake.require_portal_role=MagicMock();self.fake.portal_audit=MagicMock()
        self.fake.tenant_context=lambda:(ORG,'alice')
        self.repo=MagicMock()
        self.repo.list_jobs.return_value={'jobs':[],'truncated':False}
        self.repo.enqueue_upload.return_value={'job':{'id':'queued','status':'queued'}}
        self.repo.source_context.return_value=[]
        self.api=FastAPI()
        with patch.dict(sys.modules,{'app':self.fake}),patch.object(si,'SourceRepository',return_value=self.repo),patch.dict(os.environ,{'KALIL_SOURCE_RUNNER':'false'}):
            si.install_source_intake(self.api)

    def test_mutation_requires_request_header_and_private_error(self):
        with TestClient(self.api) as client:
            response=client.post('/api/source-code/jobs',json={})
        self.assertEqual(response.status_code,403)
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.repo.enqueue_gitlab.assert_not_called()

    def test_upload_returns_queued_and_never_waits_for_model(self):
        with TestClient(self.api) as client:
            response=client.post('/api/source-code/uploads',json={'anything':'repository validates'},headers={'X-Kalisec-Request':'1'})
        self.assertEqual(response.status_code,202)
        self.assertEqual(response.json()['job']['status'],'queued')
        self.repo.authorize.assert_called_once_with(ORG,'alice',True)

    def test_context_preview_uses_read_role(self):
        with TestClient(self.api) as client:
            response=client.post('/api/source-code/snapshots/'+SNAPSHOT+'/context',json={'node_id':'n','question':'Explain'},headers={'X-Kalisec-Request':'1'})
        self.assertEqual(response.status_code,200)
        self.repo.authorize.assert_called_once_with(ORG,'alice')
        self.assertEqual(response.json(),{'source_evidence':[]})

    def test_forbidden_role_stops_before_upload_body_or_repository(self):
        self.repo.authorize.side_effect=HTTPException(403,'denied')
        with TestClient(self.api) as client:
            response=client.post('/api/source-code/uploads',content='invalid JSON',headers={'X-Kalisec-Request':'1','Content-Type':'application/json'})
        self.assertEqual(response.status_code,403)
        self.repo.enqueue_upload.assert_not_called()


def bridge_acceptance():
    """Actual repository methods against a parent-owned PostgreSQL RPC bridge."""
    import uuid
    checks=0
    def encode(value):
        if isinstance(value,(bytes,bytearray,memoryview)):
            return {'__bytes__':base64.b64encode(bytes(value)).decode()}
        if isinstance(value,tuple):return [encode(item) for item in value]
        if isinstance(value,list):return [encode(item) for item in value]
        return value
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*_):pass
        def execute(self,sql,params=()):
            pieces=sql.split('%s')
            sql=''.join(part+('$'+str(index+1) if index<len(pieces)-1 else '') for index,part in enumerate(pieces))
            print(json.dumps({'query':sql,'params':encode(params)}),flush=True)
            response=json.loads(sys.stdin.readline())
            if response.get('error'):raise RuntimeError(response['error'])
            names=response.get('fields',[])
            rows=[]
            for raw in response.get('rows',[]):
                values=[]
                for name in names:
                    value=raw[name]
                    if isinstance(value,dict) and set(value)=={'__bytes__'}:value=base64.b64decode(value['__bytes__'])
                    if isinstance(value,str) and name in {'created_at','updated_at','lease_until','started_at','finished_at'}:
                        value=datetime.fromisoformat(value.replace('Z','+00:00'))
                    values.append(value)
                rows.append(tuple(values))
            self.rows=rows
        def fetchone(self):return self.rows.pop(0) if self.rows else None
        def fetchall(self):rows=self.rows;self.rows=[];return rows
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def scoped(org):
        conn=Connection()
        with conn.cursor() as cur:
            cur.execute('BEGIN')
            cur.execute('SET LOCAL ROLE aegis_runtime')
            cur.execute("SELECT set_config('aegis.organization_id',%s,true)",(org,))
        try:
            yield conn
            with conn.cursor() as cur:cur.execute('COMMIT')
        except Exception:
            with conn.cursor() as cur:cur.execute('ROLLBACK')
            raise
    def role(conn,org,subject,write=False):
        if org!=ORG or not subject.startswith('bridge'):raise HTTPException(403,'forbidden')
    def audit(cur,org,subject,event,ref):
        cur.execute('INSERT INTO audit.events(organization_id,actor_subject,event_type,resource_reference) VALUES(%s,%s,%s,%s)',(org,subject,event,ref))
    repo=si.SourceRepository(scoped,role,audit)
    payload={'application_id':APP,'label':'Sample','subpath':'src','archive_base64':base64.b64encode(fixture_archive()).decode()}
    created=repo.enqueue_upload(ORG,'bridge-main',payload)['job']
    assert created['status']=='queued';checks+=1
    assert repo.list_jobs(ORG,'bridge-main')['jobs'][0]['id']==created['id'];checks+=1
    claimed=repo.claim_job(ORG,'bridge-main')
    assert claimed['id']==created['id'] and claimed['archive']==fixture_archive();checks+=1
    assert repo.claim_job(ORG,'bridge-main') is None;checks+=1
    repo.progress(ORG,'bridge-main',claimed['id'],claimed['worker_token'],'analyzing')
    result=fixture_analysis();revision=result['snapshot']['source']['revision']
    completed=repo.complete_job(ORG,'bridge-main',claimed,revision,revision.rsplit(':',1)[1],result);checks+=1
    capture=repo.capture_detail(ORG,'bridge-main',completed['capture_id'])
    assert capture['capture']['snapshot_id']==completed['snapshot_id'] and 'text' not in capture['files'][0]
    assert capture['capture']['subpath']=='src' and repo.list_captures(ORG,'bridge-main')['captures'][0]['subpath']=='src';checks+=1
    file=repo.file_detail(ORG,'bridge-main',completed['capture_id'],capture['files'][0]['id'])['file']
    assert file['text']==result['files'][0]['text'];checks+=1
    contexts=repo.source_context(ORG,'bridge-main',completed['snapshot_id'],file['id'],'Explain hello')
    assert contexts and contexts[0]['file_sha256']==file['sha256'];checks+=1
    assert repo.list_captures(ORG,'bridge-other')['captures']==[];checks+=1
    failed=repo.enqueue_upload(ORG,'bridge-fail',payload)['job']
    failed_claim=repo.claim_job(ORG,'bridge-fail')
    repo.fail_job(ORG,'bridge-fail',failed['id'],failed_claim['worker_token'],'SOURCE_ARCHIVE_INVALID')
    assert repo.list_jobs(ORG,'bridge-fail')['jobs'][0]['error_code']=='SOURCE_ARCHIVE_INVALID';checks+=1
    assert repo.expire_jobs(ORG,'bridge-main')==0;checks+=1
    with patch.object(si,'load_connectors',return_value={'app':CONFIG}):
        remote=repo.enqueue_gitlab(ORG,'bridge-gitlab',{'application_id':APP,'connector_id':'app','ref':'main','subpath':'src'})['job']
    remote_claim=repo.claim_job(ORG,'bridge-gitlab')
    assert remote_claim['connector_fingerprint']==si.connector_fingerprint(CONFIG) and remote_claim['requested_ref']=='main';checks+=1
    repo.fail_job(ORG,'bridge-gitlab',remote['id'],remote_claim['worker_token'],'SOURCE_CONNECTOR_CHANGED')
    # Exercise capture quota during completion: nineteen captures allow two
    # queued jobs, but the twenty-first capture must be rolled back atomically.
    for number in range(19):
        repo.enqueue_upload(ORG,'bridge-quota',payload)
        claim=repo.claim_job(ORG,'bridge-quota')
        result=fixture_analysis()
        result['snapshot']['source']['captured_at']=f'2026-12-18T17:00:{number:02d}Z'
        repo.complete_job(ORG,'bridge-quota',claim,revision,revision.rsplit(':',1)[1],result)
    repo.enqueue_upload(ORG,'bridge-quota',payload);repo.enqueue_upload(ORG,'bridge-quota',payload)
    claim=repo.claim_job(ORG,'bridge-quota');result=fixture_analysis();result['snapshot']['source']['captured_at']='2026-12-18T17:01:00Z'
    repo.complete_job(ORG,'bridge-quota',claim,revision,revision.rsplit(':',1)[1],result)
    claim=repo.claim_job(ORG,'bridge-quota');result=fixture_analysis();result['snapshot']['source']['captured_at']='2026-12-18T17:01:01Z'
    rejected=False
    try:repo.complete_job(ORG,'bridge-quota',claim,revision,revision.rsplit(':',1)[1],result)
    except HTTPException:rejected=True
    assert rejected and len(repo.list_captures(ORG,'bridge-quota')['captures'])==20;checks+=1
    with repo.connection(ORG,'bridge-quota') as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT count(*) FROM architecture.snapshots WHERE organization_id=%s AND owner_subject=%s',(ORG,'bridge-quota'))
            assert cur.fetchone()[0]==20;checks+=1
    repo.fail_job(ORG,'bridge-quota',claim['id'],claim['worker_token'],'SOURCE_CAPTURE_LIMIT')
    print(json.dumps({'done':checks}),flush=True)


if __name__=='__main__':
    if sys.argv[1:]==['--bridge']:bridge_acceptance()
    else:unittest.main()
