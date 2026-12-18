import hashlib
import io
import unittest
import zipfile
from unittest.mock import MagicMock,patch

from source_intake.provider import SourceError
from source_intake.source_intake import connector_fingerprint,validate_analysis
from source_intake.source_worker import analyze_isolated,process_job,SourceRunner

CONFIG={'id':'app','label':'Sample','base_url':'https://gitlab.example.internal','project_id':1,
        'token_file':'/etc/kalisec-source-secrets/app.token','ca_file':None}


def archive():
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        z.writestr('app.py','raise RuntimeError("REPOSITORY_CODE_MUST_NOT_RUN")\n\ndef answer():\n    return "ready"\n')
    return out.getvalue()


def job(kind='zip'):
    return {'id':'job','worker_token':'lease','kind':kind,'application_name':'Sample','label':'Sample',
            'connector_id':'app' if kind=='gitlab' else None,'connector_fingerprint':connector_fingerprint(CONFIG) if kind=='gitlab' else None,
            'requested_ref':'main' if kind=='gitlab' else None,'subpath':'','archive':archive() if kind=='zip' else None}


class WorkerTests(unittest.TestCase):
    def test_real_bounded_child_parses_without_running_repository(self):
        raw=archive();revision='archive:sha256:'+hashlib.sha256(raw).hexdigest()
        result=analyze_isolated(raw,application='Sample',revision=revision,label='Sample',captured_at='2026-12-18T17:00:00Z',strip_root=False,subpath='')
        validate_analysis(result,application='Sample',revision=revision,label='Sample')
        self.assertIn('REPOSITORY_CODE_MUST_NOT_RUN',result['files'][0]['text'])
        self.assertTrue(any(s['name']=='answer' for s in result['files'][0]['symbols']))

    def test_changed_connector_target_fails_before_request(self):
        repo,fetch=MagicMock(),MagicMock()
        outcome=process_job(repo,'org','owner',job('gitlab'),fetcher=fetch,config_loader=lambda:{'app':{**CONFIG,'project_id':2}})
        self.assertEqual(outcome,'failed');fetch.assert_not_called()
        repo.fail_job.assert_called_once_with('org','owner','job','lease','SOURCE_CONNECTOR_CHANGED')

    def test_upload_path_never_reads_connector_or_fetches(self):
        repo,fetch,loader,analyze=MagicMock(),MagicMock(),MagicMock(),MagicMock(return_value={'result':'fixture'})
        self.assertEqual(process_job(repo,'org','owner',job(),fetcher=fetch,config_loader=loader,analyze=analyze),'succeeded')
        fetch.assert_not_called();loader.assert_not_called()
        kwargs=analyze.call_args.kwargs
        self.assertFalse(kwargs['strip_root']);self.assertTrue(kwargs['revision'].startswith('archive:sha256:'))
        self.assertEqual(repo.progress.call_count,2)

    def test_gitlab_exact_revision_and_archive_path_are_preserved(self):
        raw=archive();fetch=MagicMock(return_value={'archive':raw,'revision':'a'*40,'archive_sha256':hashlib.sha256(raw).hexdigest()})
        repo,analyze=MagicMock(),MagicMock(return_value={'result':'fixture'})
        current=job('gitlab');current['subpath']='service'
        self.assertEqual(process_job(repo,'org','owner',current,fetcher=fetch,config_loader=lambda:{'app':CONFIG},analyze=analyze),'succeeded')
        fetch.assert_called_once_with(CONFIG,'main',subpath='service')
        self.assertEqual(analyze.call_args.kwargs['revision'],'a'*40)
        self.assertEqual(analyze.call_args.kwargs['subpath'],'')
        self.assertTrue(analyze.call_args.kwargs['strip_root'])

    def test_error_is_fixed_and_is_not_retried(self):
        repo=MagicMock();analyze=MagicMock(side_effect=RuntimeError('secret source contents'))
        self.assertEqual(process_job(repo,'org','owner',job(),analyze=analyze),'failed')
        self.assertEqual(analyze.call_count,1)
        repo.fail_job.assert_called_once_with('org','owner','job','lease','SOURCE_PROCESSING_FAILED')

    def test_child_sanitizes_environment_and_no_shell(self):
        class FakeProcess:
            returncode=0
        seen={}
        def run(command,**kwargs):
            seen.update(command=command,kwargs=kwargs)
            kwargs['stdout'].write(b'{"error":"SOURCE_ARCHIVE_INVALID"}')
            return FakeProcess()
        with patch('source_intake.source_worker.subprocess.run',side_effect=run):
            with self.assertRaises(SourceError):
                analyze_isolated(b'PK',application='Sample',revision='r',label='Sample',captured_at='2026-12-18T17:00:00Z',strip_root=False,subpath='')
        self.assertNotIn('DATABASE_URL',seen['kwargs']['env'])
        self.assertNotIn('shell',seen['kwargs'])
        self.assertEqual(seen['kwargs']['timeout'],90)

    def test_missing_identity_does_not_start_runner(self):
        runner=SourceRunner(MagicMock(),'','')
        runner.start();self.assertIsNone(runner.thread)


if __name__=='__main__':unittest.main()
