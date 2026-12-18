"""Durable source acquisition runner and bounded archive-analysis child.

The child parses code as inert text/AST. It never runs commands from a repository,
loads its modules, installs packages, or opens paths declared by source content.
"""
import base64
import hashlib
import json
import logging
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timezone

from .provider import SourceError, fetch_gitlab, load_connectors

LOGGER = logging.getLogger("uvicorn.error")
MAX_CHILD_INPUT = 14 * 1024 * 1024
MAX_CHILD_OUTPUT = 32 * 1024 * 1024
CHILD_TIMEOUT = 90


def _json(data):
    def pairs(items):
        result={}
        for key,value in items:
            if key in result: raise ValueError("duplicate")
            result[key]=value
        return result
    def constant(_): raise ValueError("nonfinite")
    return json.loads(data,object_pairs_hook=pairs,parse_constant=constant)


def analyze_isolated(archive, *, application, revision, label, captured_at, strip_root, subpath):
    """Pass bounded input/output through unlinked files; no secret environment."""
    import code_explorer
    payload={"archive_base64":base64.b64encode(archive).decode("ascii"),"application":application,
             "revision":revision,"label":label,"captured_at":captured_at,
             "strip_root":strip_root,"subpath":subpath}
    encoded=json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode()
    if len(encoded)>MAX_CHILD_INPUT: raise SourceError("SOURCE_ANALYSIS_LIMIT",413)
    trusted_paths=[str(Path(__file__).resolve().parent.parent),str(Path(code_explorer.__file__).resolve().parent)]
    env={"PYTHONPATH":os.pathsep.join(dict.fromkeys(trusted_paths)),
         "PYTHONDONTWRITEBYTECODE":"1","PYTHONUNBUFFERED":"1","LANG":"C.UTF-8"}
    try:
        with tempfile.TemporaryFile() as incoming,tempfile.TemporaryFile() as outgoing:
            incoming.write(encoded);incoming.seek(0)
            try:
                completed=subprocess.run([sys.executable,"-m","source_intake.source_worker","--analyze"],
                    stdin=incoming,stdout=outgoing,stderr=subprocess.DEVNULL,env=env,
                    cwd=str(Path(__file__).resolve().parent.parent),timeout=CHILD_TIMEOUT,
                    check=False,close_fds=True)
            except subprocess.TimeoutExpired:
                raise SourceError("SOURCE_ANALYSIS_TIMEOUT",504) from None
            outgoing.seek(0)
            raw=outgoing.read(MAX_CHILD_OUTPUT+1)
        if len(raw)>MAX_CHILD_OUTPUT: raise SourceError("SOURCE_ANALYSIS_LIMIT",413)
        if completed.returncode!=0: raise SourceError("SOURCE_ANALYSIS_FAILED",422)
        try:
            result=_json(raw)
        except (ValueError,UnicodeError,RecursionError):
            raise SourceError("SOURCE_ANALYSIS_INVALID",422) from None
        if isinstance(result,dict) and set(result)=={"error"}:
            raise SourceError(result["error"])
        return result
    except SourceError:
        raise
    except OSError:
        raise SourceError("SOURCE_ANALYSIS_UNAVAILABLE",503) from None


def process_job(repository,org,subject,job,*,fetcher=fetch_gitlab,analyze=analyze_isolated,config_loader=load_connectors):
    from .source_intake import connector_fingerprint
    try:
        if job["kind"]=="gitlab":
            config=config_loader().get(job["connector_id"])
            if config is None: raise SourceError("SOURCE_CONNECTOR_NOT_FOUND",404)
            if connector_fingerprint(config)!=job["connector_fingerprint"]:
                raise SourceError("SOURCE_CONNECTOR_CHANGED",409)
            fetched=fetcher(config,job["requested_ref"],subpath=job["subpath"])
            archive,revision=fetched["archive"],fetched["revision"]
            archive_sha=hashlib.sha256(archive).hexdigest()
            if archive_sha!=fetched["archive_sha256"]: raise SourceError("SOURCE_ARCHIVE_INVALID")
        else:
            archive=job["archive"]
            archive_sha=hashlib.sha256(archive).hexdigest()
            revision="archive:sha256:"+archive_sha
        repository.progress(org,subject,job["id"],job["worker_token"],"analyzing")
        result=analyze(archive,application=job["application_name"],revision=revision,label=job["label"],
            captured_at=datetime.now(timezone.utc).isoformat(),strip_root=job["kind"]=="gitlab",
            subpath="" if job["kind"]=="gitlab" else job["subpath"])
        repository.progress(org,subject,job["id"],job["worker_token"],"saving")
        repository.complete_job(org,subject,job,revision,archive_sha,result)
        LOGGER.info("source_job_end job=%s outcome=succeeded",job["id"])
        return "succeeded"
    except Exception as exc:
        # Never expose raw source/provider/SQL exceptions or credentials.
        code=exc.code if isinstance(exc,SourceError) else getattr(exc,"detail",None)
        if not isinstance(code,str) or re.fullmatch(r"SOURCE_[A-Z0-9_]+",code) is None:
            code="SOURCE_PROCESSING_FAILED"
        try:
            repository.fail_job(org,subject,job["id"],job["worker_token"],code)
        except Exception:
            # Lease expiry will produce a durable interrupted result after restart.
            code="SOURCE_STORAGE_UNAVAILABLE"
        LOGGER.warning("source_job_end job=%s outcome=failed code=%s",job["id"],code)
        return "failed"


class SourceRunner:
    def __init__(self,repository,org,subject):
        self.repository,self.org,self.subject=repository,org,subject
        self.event=threading.Event()
        self.thread=None

    def start(self):
        if not self.org or not self.subject:
            LOGGER.warning("source_runner_unavailable code=SOURCE_IDENTITY_UNAVAILABLE")
            return
        if self.thread is not None and self.thread.is_alive(): return
        self.event.clear()
        self.thread=threading.Thread(target=self._run,name="kalisec-source-runner",daemon=True)
        self.thread.start()

    def stop(self):
        self.event.set()
        if self.thread is not None:
            # Do not hold app shutdown for a provider timeout. Unfinished claims
            # remain durable and are explicitly failed when their lease expires.
            self.thread.join(timeout=2)

    def _run(self):
        while not self.event.is_set():
            try:
                self.repository.expire_jobs(self.org,self.subject)
                job=self.repository.claim_job(self.org,self.subject)
                if job is not None:
                    process_job(self.repository,self.org,self.subject,job)
                    continue
            except Exception:
                LOGGER.warning("source_runner_wait code=SOURCE_RUNNER_UNAVAILABLE")
            self.event.wait(5)


def _child():
    import resource
    # Applied inside the fresh child; avoid unsafe preexec_fn in a threaded Core.
    resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
    resource.setrlimit(resource.RLIMIT_CPU,(60,60))
    resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_CHILD_OUTPUT,MAX_CHILD_OUTPUT))
    resource.setrlimit(resource.RLIMIT_NOFILE,(32,32))
    from .analyzer import analyze_archive
    raw=sys.stdin.buffer.read(MAX_CHILD_INPUT+1)
    try:
        if len(raw)>MAX_CHILD_INPUT: raise SourceError("SOURCE_ANALYSIS_LIMIT",413)
        payload=_json(raw)
        if not isinstance(payload,dict) or set(payload)!={"archive_base64","application","revision","label","captured_at","strip_root","subpath"}:
            raise SourceError("SOURCE_ANALYSIS_INVALID")
        archive=base64.b64decode(payload.pop("archive_base64"),validate=True)
        result=analyze_archive(archive,**payload)
        output=json.dumps(result,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
        if len(output)>MAX_CHILD_OUTPUT: raise SourceError("SOURCE_ANALYSIS_LIMIT",413)
    except SourceError as exc:
        output=json.dumps({"error":exc.code},separators=(",",":")).encode()
    except Exception:
        output=b'{"error":"SOURCE_ANALYSIS_FAILED"}'
    sys.stdout.buffer.write(output)


if __name__=="__main__":
    if sys.argv[1:]!=["--analyze"]:
        raise SystemExit(2)
    _child()
