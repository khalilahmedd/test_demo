"""Private, durable source intake and exact captured-source retrieval.

All remote acquisition uses approved connector definitions. Captured code is
data: neither the API nor the runner imports or executes repository contents.
"""
import base64
import binascii
import hashlib
import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from code_explorer import canonical_bytes, private_json, read_json_request, validate_snapshot
from .provider import SourceError, load_connectors, public_connectors, safe_ref, safe_subpath

MAX_UPLOAD_BODY = 14 * 1024 * 1024
MAX_ARCHIVE = 10 * 1024 * 1024
MAX_FILES = 500
MAX_CAPTURE_BYTES = 20 * 1024 * 1024
MAX_FILE_BYTES = 512 * 1024
LIMITS = {"archive_bytes": MAX_ARCHIVE, "expanded_bytes": 32 * 1024 * 1024,
          "archive_entries": 2000, "captured_files": MAX_FILES,
          "file_bytes": MAX_FILE_BYTES, "captured_bytes": MAX_CAPTURE_BYTES,
          "pending_jobs": 2, "captures": 20}
JOB_COLUMNS = """j.id::text,j.application_id::text,j.application_name,j.source_kind,
    j.connector_id,j.requested_ref,j.subpath,j.source_label,j.status,j.stage,
    j.error_code,j.capture_id::text,c.snapshot_id::text,j.created_at,j.updated_at"""
CAPTURE_COLUMNS = """id::text,application_id::text,application_name,assessment_id::text,
    snapshot_id::text,source_kind,connector_id,requested_ref,source_revision,source_label,
    archive_sha256,file_count,total_bytes,subpath,created_at"""
CAPTURE_FIELDS = ("id", "application_id", "application_name", "assessment_id", "snapshot_id",
    "kind", "connector_id", "requested_ref", "revision", "label", "archive_sha256",
    "file_count", "total_bytes", "subpath", "created_at")
FILE_COLUMNS = "id,path,content_sha256,language,line_count,size_bytes,symbols_json"


def _bad(code="SOURCE_REQUEST_INVALID", status=422):
    raise HTTPException(status, code)


def _text(value, maximum, *, empty=False):
    if (not isinstance(value, str) or len(value)>maximum or (not empty and not value.strip())
            or any(ord(c)<32 or ord(c)==127 for c in value)):
        _bad()
    try:
        value.encode("utf-8")
    except UnicodeError:
        _bad()
    return value


def _uuid(value):
    if not isinstance(value, str):
        _bad()
    try:
        return str(uuid.UUID(value))
    except ValueError:
        _bad()


def _exact(payload, fields):
    if not isinstance(payload, dict) or set(payload)!=set(fields):
        _bad()


def _source_lines(text):
    return [part for part in re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)",text) if part] or [""]


def _source_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except SourceError as exc:
        _bad(exc.code, exc.status)


def validate_gitlab(payload, configs):
    _exact(payload, {"application_id", "connector_id", "ref", "subpath"})
    app = _uuid(payload["application_id"])
    connector_id = _text(payload["connector_id"], 80)
    if connector_id not in configs:
        _bad("SOURCE_CONNECTOR_NOT_FOUND", 404)
    return {"application_id": app, "kind": "gitlab", "connector_id": connector_id,
            "connector_fingerprint": connector_fingerprint(configs[connector_id]),
            "requested_ref": _source_call(safe_ref, payload["ref"]),
            "subpath": _source_call(safe_subpath, payload["subpath"]),
            "label": configs[connector_id]["label"], "archive": None}


def connector_fingerprint(config):
    return hashlib.sha256(canonical_bytes({"base_url":config["base_url"],"project_id":config["project_id"]})).hexdigest()


def validate_upload(payload):
    _exact(payload, {"application_id", "label", "subpath", "archive_base64"})
    app, label = _uuid(payload["application_id"]), _text(payload["label"], 200).strip()
    encoded = payload["archive_base64"]
    if not isinstance(encoded, str) or len(encoded)>((MAX_ARCHIVE+2)//3)*4:
        _bad("SOURCE_ARCHIVE_LIMIT", 413)
    try:
        archive = base64.b64decode(encoded, validate=True)
    except (ValueError, UnicodeError, binascii.Error):
        _bad("SOURCE_ARCHIVE_INVALID")
    if not 1<=len(archive)<=MAX_ARCHIVE:
        _bad("SOURCE_ARCHIVE_LIMIT", 413)
    if not archive.startswith(b"PK"):
        _bad("SOURCE_ARCHIVE_INVALID")
    return {"application_id": app, "kind": "zip", "connector_id": None,
            "connector_fingerprint": None,
            "requested_ref": None, "subpath": _source_call(safe_subpath, payload["subpath"]),
            "label": label, "archive": archive}


def _times(value, keys):
    for key in keys:
        if value.get(key) is not None:
            value[key] = value[key].isoformat()
    return value


def _job(row):
    return _times(dict(zip(("id", "application_id", "application_name", "kind", "connector_id",
        "requested_ref", "subpath", "label", "status", "stage", "error_code", "capture_id",
        "snapshot_id", "created_at", "updated_at"), row)), ("created_at", "updated_at"))


def _capture(row):
    return _times(dict(zip(CAPTURE_FIELDS, row)), ("created_at",))


def _file(row, with_text=False):
    fields = ("id", "path", "sha256", "language", "line_count", "size_bytes", "symbols")
    return dict(zip(fields + (("text",) if with_text else ()), row))


def validate_analysis(result, *, application, revision, label):
    """Validate the child-process protocol before entering the write transaction."""
    if not isinstance(result, dict) or set(result)!={"snapshot", "files", "coverage"}:
        _bad("SOURCE_ANALYSIS_INVALID")
    try:
        graph = validate_snapshot(result["snapshot"])
        graph_bytes = canonical_bytes(graph)
    except HTTPException:
        _bad("SOURCE_ANALYSIS_INVALID")
    if (graph["application"]!=application or graph["source"]["revision"]!=revision
            or graph["source"]["label"]!=label or len(graph_bytes)>2*1024*1024):
        _bad("SOURCE_ANALYSIS_INVALID")
    files = result["files"]
    if not isinstance(files, list) or not 1<=len(files)<=MAX_FILES:
        _bad("SOURCE_ANALYSIS_INVALID")
    paths, ids, total = set(), set(), 0
    graph_nodes={node["id"]:node for node in graph["nodes"]}
    for file in files:
        required = {"id", "path", "text", "sha256", "language", "line_count", "size_bytes", "symbols"}
        if not isinstance(file, dict) or set(file)!=required:
            _bad("SOURCE_ANALYSIS_INVALID")
        path = file["path"]
        try:
            path = safe_subpath(path)
            raw = file["text"].encode("utf-8")
        except (SourceError, UnicodeError, AttributeError):
            _bad("SOURCE_ANALYSIS_INVALID")
        if (not path or path in paths or file["id"] in ids
                or file["id"]!="file:"+hashlib.sha256(path.encode()).hexdigest()[:24]
                or len(raw)>MAX_FILE_BYTES or b"\x00" in raw
                or file["sha256"]!=hashlib.sha256(raw).hexdigest()
                or type(file["size_bytes"]) is not int or file["size_bytes"]!=len(raw)
                or type(file["line_count"]) is not int or file["line_count"]!=len(_source_lines(file["text"]))
                or not isinstance(file["language"], str) or not 1<=len(file["language"])<=40
                or not isinstance(file["symbols"], list) or len(file["symbols"])>1000):
            _bad("SOURCE_ANALYSIS_INVALID")
        for symbol in file["symbols"]:
            if (not isinstance(symbol, dict)
                    or not {"name", "kind", "line", "end_line", "evidence"}.issubset(symbol)
                    or set(symbol)-{"name", "kind", "line", "end_line", "evidence", "node_id"}
                    or not isinstance(symbol["name"], str) or not 1<=len(symbol["name"])<=200
                    or symbol["kind"] not in {"function", "class"}
                    or symbol["evidence"] not in {"static", "inferred"}
                    or type(symbol["line"]) is not int or type(symbol["end_line"]) is not int
                    or not 1<=symbol["line"]<=symbol["end_line"]<=file["line_count"]):
                _bad("SOURCE_ANALYSIS_INVALID")
            if "node_id" in symbol:
                represented=graph_nodes.get(symbol["node_id"])
                if represented is None or (represented["path"],represented["label"],represented["kind"],represented["line"],represented["end_line"],represented["evidence"])!=(path,symbol["name"],symbol["kind"],symbol["line"],symbol["end_line"],symbol["evidence"]):
                    _bad("SOURCE_ANALYSIS_INVALID")
        paths.add(path); ids.add(file["id"]); total += len(raw)
    if total>MAX_CAPTURE_BYTES or any(n["path"] and n["kind"]!="external" and n["path"] not in paths for n in graph["nodes"]):
        _bad("SOURCE_ANALYSIS_INVALID")
    files_by_path={file["path"]:file for file in files}
    for node in graph["nodes"]:
        if node["kind"]=="external": continue
        file=files_by_path.get(node["path"])
        if file is None or node["language"]!=file["language"]:
            _bad("SOURCE_ANALYSIS_INVALID")
        if node["line"] is not None and not 1<=node["line"]<=node["end_line"]<=file["line_count"]:
            _bad("SOURCE_ANALYSIS_INVALID")
        if node["kind"]=="file" and (node["id"]!=file["id"] or node["line"]!=1 or node["end_line"]!=file["line_count"]):
            _bad("SOURCE_ANALYSIS_INVALID")
    if result["coverage"]!=graph["coverage"] or not isinstance(result["coverage"], dict) or len(canonical_bytes(result["coverage"]))>1024*1024:
        _bad("SOURCE_ANALYSIS_INVALID")
    return result


class SourceRepository:
    def __init__(self, scoped_connection, require_role, audit):
        self.scoped_connection, self.require_role, self.audit = scoped_connection, require_role, audit

    @contextmanager
    def connection(self, org, subject, write=False):
        try:
            with self.scoped_connection(org) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('kalisec.code_subject',%s,true),set_config('statement_timeout','60000',true),set_config('lock_timeout','10000',true)", (subject,))
                self.require_role(conn, org, subject, write=write)
                yield conn
        except HTTPException:
            raise
        except Exception:
            _bad("SOURCE_STORAGE_UNAVAILABLE", 503)

    def authorize(self, org, subject, write=False):
        with self.connection(org, subject, write):
            pass

    def _owner_lock(self, cur, org, subject):
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('kalisec-source-owner'),hashtext(%s))", (org+":"+subject,))

    def list_jobs(self, org, subject):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT "+JOB_COLUMNS+" FROM source_intake.jobs j LEFT JOIN source_intake.captures c ON c.organization_id=j.organization_id AND c.owner_subject=j.owner_subject AND c.id=j.capture_id WHERE j.organization_id=%s AND j.owner_subject=%s ORDER BY j.created_at DESC,j.id LIMIT 51", (org, subject))
                rows=cur.fetchall()
                return {"jobs": [_job(row) for row in rows[:50]], "truncated": len(rows)>50}

    def _enqueue(self, org, subject, request):
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                self._owner_lock(cur, org, subject)
                cur.execute("SELECT project_id::text,name FROM assessment.applications WHERE organization_id=%s AND id=%s", (org, request["application_id"]))
                app = cur.fetchone()
                if app is None:
                    _bad("SOURCE_APPLICATION_NOT_FOUND", 404)
                cur.execute("SELECT count(*) FROM source_intake.jobs WHERE organization_id=%s AND owner_subject=%s AND status IN ('queued','running')", (org, subject))
                if cur.fetchone()[0]>=2:
                    _bad("SOURCE_JOB_LIMIT", 409)
                cur.execute("SELECT count(*) FROM source_intake.captures WHERE organization_id=%s AND owner_subject=%s", (org, subject))
                if cur.fetchone()[0]>=20:
                    _bad("SOURCE_CAPTURE_LIMIT", 409)
                job_id = str(uuid.uuid4())
                cur.execute("""INSERT INTO source_intake.jobs(id,organization_id,owner_subject,application_id,
                    assessment_id,application_name,source_kind,connector_id,connector_fingerprint,requested_ref,subpath,source_label,archive_bytes)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (job_id,org,subject,request["application_id"],app[0],app[1],request["kind"],request["connector_id"],request["connector_fingerprint"],request["requested_ref"],request["subpath"],request["label"],request["archive"]))
                self.audit(cur,org,subject,"source_intake.job.queued",job_id)
                cur.execute("SELECT "+JOB_COLUMNS+" FROM source_intake.jobs j LEFT JOIN source_intake.captures c ON c.organization_id=j.organization_id AND c.owner_subject=j.owner_subject AND c.id=j.capture_id WHERE j.organization_id=%s AND j.owner_subject=%s AND j.id=%s", (org,subject,job_id))
                return {"job":_job(cur.fetchone())}

    def enqueue_gitlab(self, org, subject, payload):
        request = validate_gitlab(payload, _source_call(load_connectors))
        return self._enqueue(org,subject,request)

    def enqueue_upload(self, org, subject, payload):
        return self._enqueue(org,subject,validate_upload(payload))

    def list_captures(self,org,subject):
        with self.connection(org,subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT "+CAPTURE_COLUMNS+" FROM source_intake.captures WHERE organization_id=%s AND owner_subject=%s ORDER BY created_at DESC,id LIMIT 101",(org,subject))
                rows=cur.fetchall()
                return {"captures":[_capture(row) for row in rows[:100]],"truncated":len(rows)>100}

    def capture_detail(self,org,subject,capture_id):
        with self.connection(org,subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT "+CAPTURE_COLUMNS+",coverage_json FROM source_intake.captures WHERE organization_id=%s AND owner_subject=%s AND id=%s",(org,subject,str(capture_id)))
                row=cur.fetchone()
                if row is None: _bad("SOURCE_CAPTURE_NOT_FOUND",404)
                cur.execute("SELECT "+FILE_COLUMNS+" FROM source_intake.files WHERE organization_id=%s AND owner_subject=%s AND capture_id=%s ORDER BY path",(org,subject,str(capture_id)))
                split=len(CAPTURE_FIELDS)
                return {"capture":_capture(row[:split]),"coverage":row[split],"files":[_file(file) for file in cur.fetchall()]}

    def file_detail(self,org,subject,capture_id,file_id):
        if not isinstance(file_id,str) or re.fullmatch(r"file:[0-9a-f]{24}",file_id) is None:
            _bad("SOURCE_FILE_NOT_FOUND",404)
        with self.connection(org,subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT "+FILE_COLUMNS+",content_text FROM source_intake.files WHERE organization_id=%s AND owner_subject=%s AND capture_id=%s AND id=%s",(org,subject,str(capture_id),file_id))
                row=cur.fetchone()
                if row is None: _bad("SOURCE_FILE_NOT_FOUND",404)
                self.audit(cur,org,subject,"source_intake.file.read",str(capture_id)+":"+file_id)
                return {"file":_file(row,True)}

    def source_context(self,org,subject,snapshot_id,node_id,question):
        from .analyzer import retrieve_ranges
        if not isinstance(node_id,str) or not 1<=len(node_id)<=180 or not isinstance(question,str) or not 1<=len(question.strip())<=500:
            _bad("SOURCE_CONTEXT_INVALID")
        if any((ord(c)<32 and c not in "\n\r\t") or ord(c)==127 for c in question):
            _bad("SOURCE_CONTEXT_INVALID")
        try: question.encode("utf-8")
        except UnicodeError: _bad("SOURCE_CONTEXT_INVALID")
        with self.connection(org,subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT snapshot_json FROM architecture.snapshots WHERE organization_id=%s AND owner_subject=%s AND id=%s",(org,subject,str(snapshot_id)))
                row=cur.fetchone()
                if row is None: _bad("CODE_SNAPSHOT_NOT_FOUND",404)
                node=next((node for node in row[0]["nodes"] if node["id"]==node_id),None)
                if node is None: _bad("EXPLAIN_NODE_NOT_FOUND",404)
                cur.execute("SELECT id::text FROM source_intake.captures WHERE organization_id=%s AND owner_subject=%s AND snapshot_id=%s",(org,subject,str(snapshot_id)))
                capture=cur.fetchone()
                if capture is None: return []
                cur.execute("SELECT "+FILE_COLUMNS+",content_text FROM source_intake.files WHERE organization_id=%s AND owner_subject=%s AND capture_id=%s AND path=%s",(org,subject,capture[0],node["path"]))
                files=[_file(item,True) for item in cur.fetchall()]
                self.audit(cur,org,subject,"source_intake.context.read",str(snapshot_id))
        return _source_call(retrieve_ranges,files,node,question,max_bytes=6000)

    def expire_jobs(self,org,subject):
        with self.connection(org,subject,True) as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE source_intake.jobs SET status='failed',stage='failed',error_code='SOURCE_JOB_INTERRUPTED',
                    archive_bytes=NULL,lease_until=NULL,finished_at=now(),updated_at=now()
                    WHERE organization_id=%s AND owner_subject=%s AND status='running' AND lease_until<=now() RETURNING id::text""",(org,subject))
                rows=cur.fetchall()
                for row in rows: self.audit(cur,org,subject,"source_intake.job.interrupted",row[0])
                return len(rows)

    def claim_job(self,org,subject):
        with self.connection(org,subject,True) as conn:
            with conn.cursor() as cur:
                self._owner_lock(cur,org,subject)
                # Preserve the single-acquisition contract even if two processes start accidentally.
                cur.execute("SELECT count(*) FROM source_intake.jobs WHERE organization_id=%s AND owner_subject=%s AND status='running'",(org,subject))
                if cur.fetchone()[0]: return None
                cur.execute("SELECT id::text FROM source_intake.jobs WHERE organization_id=%s AND owner_subject=%s AND status='queued' ORDER BY created_at,id LIMIT 1",(org,subject))
                row=cur.fetchone()
                if row is None: return None
                token=str(uuid.uuid4())
                cur.execute("""UPDATE source_intake.jobs SET status='running',stage=CASE WHEN source_kind='gitlab' THEN 'fetching' ELSE 'analyzing' END,
                    worker_token=%s,started_at=now(),updated_at=now(),lease_until=now()+interval '600 seconds'
                    WHERE organization_id=%s AND owner_subject=%s AND id=%s AND status='queued'
                    RETURNING id::text,application_id::text,assessment_id::text,application_name,source_kind,
                    connector_id,connector_fingerprint,requested_ref,subpath,source_label,archive_bytes,worker_token::text""",(token,org,subject,row[0]))
                claimed=cur.fetchone()
                if claimed is None: return None
                result=dict(zip(("id","application_id","assessment_id","application_name","kind","connector_id","connector_fingerprint","requested_ref","subpath","label","archive","worker_token"),claimed))
                if result["archive"] is not None: result["archive"]=bytes(result["archive"])
                self.audit(cur,org,subject,"source_intake.job.started",result["id"])
                return result

    def progress(self,org,subject,job_id,token,stage):
        if stage not in {"fetching","analyzing","saving"}: _bad("SOURCE_JOB_INVALID")
        with self.connection(org,subject,True) as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE source_intake.jobs SET stage=%s,updated_at=now()
                  WHERE organization_id=%s AND owner_subject=%s AND id=%s AND worker_token=%s AND status='running' AND lease_until>now()
                  RETURNING id""",(stage,org,subject,job_id,token))
                if cur.fetchone() is None: _bad("SOURCE_JOB_LEASE_LOST",409)

    def fail_job(self,org,subject,job_id,token,code):
        if not isinstance(code,str) or re.fullmatch(r"SOURCE_[A-Z0-9_]+",code) is None: code="SOURCE_PROCESSING_FAILED"
        with self.connection(org,subject,True) as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE source_intake.jobs SET status='failed',stage='failed',error_code=%s,
                  archive_bytes=NULL,lease_until=NULL,finished_at=now(),updated_at=now()
                  WHERE organization_id=%s AND owner_subject=%s AND id=%s AND worker_token=%s AND status='running' RETURNING id::text""",(code,org,subject,job_id,token))
                row=cur.fetchone()
                if row is not None: self.audit(cur,org,subject,"source_intake.job.failed",job_id)

    def complete_job(self,org,subject,job,revision,archive_sha256,result):
        result=validate_analysis(result,application=job["application_name"],revision=revision,label=job["label"])
        if not isinstance(archive_sha256,str) or re.fullmatch(r"[0-9a-f]{64}",archive_sha256) is None: _bad("SOURCE_ANALYSIS_INVALID")
        if job["kind"]=="gitlab" and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}",revision) is None: _bad("SOURCE_ANALYSIS_INVALID")
        if job["kind"]=="zip" and revision!="archive:sha256:"+archive_sha256: _bad("SOURCE_ANALYSIS_INVALID")
        graph,files=result["snapshot"],result["files"]
        raw=canonical_bytes(graph)
        digest=hashlib.sha256(raw).hexdigest()
        manifest=hashlib.sha256(canonical_bytes([{ "path":f["path"],"sha256":f["sha256"]} for f in sorted(files,key=lambda f:f["path"])])).hexdigest()
        capture_id,snapshot_id=str(uuid.uuid4()),str(uuid.uuid4())
        with self.connection(org,subject,True) as conn:
            with conn.cursor() as cur:
                self._owner_lock(cur,org,subject)
                cur.execute("SELECT id FROM source_intake.jobs WHERE organization_id=%s AND owner_subject=%s AND id=%s AND worker_token=%s AND status='running' AND lease_until>now()",(org,subject,job["id"],job["worker_token"]))
                if cur.fetchone() is None: _bad("SOURCE_JOB_LEASE_LOST",409)
                cur.execute("SELECT count(*) FROM source_intake.captures WHERE organization_id=%s AND owner_subject=%s",(org,subject))
                if cur.fetchone()[0]>=20: _bad("SOURCE_CAPTURE_LIMIT",409)
                cur.execute("""INSERT INTO architecture.snapshots(id,organization_id,owner_subject,application_id,assessment_id,
                    application_name,source_revision,source_label,generator_name,generator_version,node_count,edge_count,content_sha256,original_json,snapshot_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                    (snapshot_id,org,subject,job["application_id"],job["assessment_id"],job["application_name"],revision,graph["source"]["label"],graph["generator"]["name"],graph["generator"]["version"],len(graph["nodes"]),len(graph["edges"]),digest,raw,raw.decode()))
                cur.execute("""INSERT INTO source_intake.captures(id,organization_id,owner_subject,job_id,snapshot_id,application_id,assessment_id,
                    application_name,source_kind,connector_id,requested_ref,subpath,source_revision,source_label,archive_sha256,manifest_sha256,file_count,total_bytes,coverage_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                    (capture_id,org,subject,job["id"],snapshot_id,job["application_id"],job["assessment_id"],job["application_name"],job["kind"],job["connector_id"],job["requested_ref"],job["subpath"],revision,job["label"],archive_sha256,manifest,len(files),sum(f["size_bytes"] for f in files),json.dumps(result["coverage"],ensure_ascii=False)))
                for file in files:
                    cur.execute("""INSERT INTO source_intake.files(organization_id,owner_subject,capture_id,id,path,language,content_text,content_sha256,size_bytes,line_count,symbols_json)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                      (org,subject,capture_id,file["id"],file["path"],file["language"],file["text"],file["sha256"],file["size_bytes"],file["line_count"],json.dumps(file["symbols"],ensure_ascii=False)))
                cur.execute("""UPDATE source_intake.jobs SET status='succeeded',stage='complete',capture_id=%s,source_revision=%s,
                  archive_sha256=%s,archive_bytes=NULL,lease_until=NULL,finished_at=now(),updated_at=now()
                  WHERE organization_id=%s AND owner_subject=%s AND id=%s AND worker_token=%s AND status='running' AND lease_until>now() RETURNING id""",
                  (capture_id,revision,archive_sha256,org,subject,job["id"],job["worker_token"]))
                if cur.fetchone() is None: _bad("SOURCE_JOB_LEASE_LOST",409)
                self.audit(cur,org,subject,"source_intake.capture.created",capture_id)
        return {"capture_id":capture_id,"snapshot_id":snapshot_id}


def install_source_intake(app):
    from app import scoped_connection, tenant_context, require_portal_role, portal_audit
    from .source_worker import SourceRunner
    repository=SourceRepository(scoped_connection,require_portal_role,portal_audit)
    app.state.source_intake_repository=repository
    runner=SourceRunner(repository,os.getenv("LOCAL_ORG_ID",""),os.getenv("LOCAL_USERNAME",""))
    app.state.source_intake_runner=runner

    @app.on_event("startup")
    def start_source_runner():
        if os.getenv("KALIL_SOURCE_RUNNER","true").lower()=="true": runner.start()

    @app.on_event("shutdown")
    def stop_source_runner():
        runner.stop()

    @app.middleware("http")
    async def source_private_headers(request,call_next):
        response=await call_next(request)
        if request.url.path.startswith("/api/source-code/"):
            response.headers["Cache-Control"]="no-store"
            response.headers["X-Content-Type-Options"]="nosniff"
        return response

    @app.get("/api/source-code/connectors")
    def connectors(ctx=Depends(tenant_context)):
        repository.authorize(*ctx)
        return private_json({"connectors":public_connectors(_source_call(load_connectors)),"limits":LIMITS})

    @app.get("/api/source-code/jobs")
    def jobs(ctx=Depends(tenant_context)):
        return private_json(repository.list_jobs(*ctx))

    @app.post("/api/source-code/jobs")
    async def enqueue(request:Request,ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize,*ctx,True)
        payload=await read_json_request(request,8192)
        return private_json(await run_in_threadpool(repository.enqueue_gitlab,*ctx,payload),202)

    @app.post("/api/source-code/uploads")
    async def upload(request:Request,ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize,*ctx,True)
        payload=await read_json_request(request,MAX_UPLOAD_BODY)
        return private_json(await run_in_threadpool(repository.enqueue_upload,*ctx,payload),202)

    @app.get("/api/source-code/captures")
    def captures(ctx=Depends(tenant_context)):
        return private_json(repository.list_captures(*ctx))

    @app.get("/api/source-code/captures/{capture_id}")
    def capture(capture_id:uuid.UUID,ctx=Depends(tenant_context)):
        return private_json(repository.capture_detail(*ctx,capture_id))

    @app.get("/api/source-code/captures/{capture_id}/files/{file_id}")
    def file(capture_id:uuid.UUID,file_id:str,ctx=Depends(tenant_context)):
        return private_json(repository.file_detail(*ctx,capture_id,file_id))

    @app.post("/api/source-code/snapshots/{snapshot_id}/context")
    async def context(snapshot_id:uuid.UUID,request:Request,ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize,*ctx)
        payload=await read_json_request(request,4096)
        _exact(payload,{"node_id","question"})
        return private_json({"source_evidence":await run_in_threadpool(repository.source_context,*ctx,snapshot_id,payload["node_id"],payload["question"])})

    return repository
