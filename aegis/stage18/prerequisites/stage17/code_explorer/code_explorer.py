"""Private immutable code-structure snapshots and reviewed context links.

Imported graph labels are producer assertions, not verified runtime behavior or
findings. This module never opens source paths, fetches references or runs code.
"""
import asyncio
import hashlib
import html
import json
import re
import uuid
from contextlib import contextmanager
from datetime import datetime

from fastapi import Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

SCHEMA_VERSION = "kalisec.architecture.v1"
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_NODES = 1000
MAX_EDGES = 2500
MAX_LINKS = 200
MAX_EXPLANATIONS = 50
NODE_KINDS = {"file", "module", "component", "external", "class", "function"}
EDGE_KINDS = {"imports", "depends_on", "calls", "contains"}
EVIDENCE_LABELS = {"static", "inferred", "reviewed"}
LINK_TYPES = {"workflow", "requirement", "evidence", "sast", "sca", "secret"}
RECORD_COLUMNS = """id::text, application_id::text, assessment_id::text,
    application_name, source_revision, source_label, generator_name,
    generator_version, node_count, edge_count, content_sha256, created_at"""
LINK_COLUMNS = "id::text,node_id,link_type,title,description,reference,review_state,author_subject,created_at"
EXPLANATION_COLUMNS = """id::text,node_id,model,question,input_sha256,
    source_revision,response_json,review_state,created_at,input_json::jsonb"""
PRIVATE_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _bad(code="CODE_GRAPH_INVALID", status=422):
    raise HTTPException(status, code)


def _object(value, required, optional=(), code="CODE_GRAPH_INVALID"):
    if not isinstance(value, dict) or not set(required).issubset(value) or set(value) - set(required) - set(optional):
        _bad(code)
    return value


def _text(value, maximum, *, empty=False, multiline=False, code="CODE_GRAPH_INVALID"):
    if not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip()):
        _bad(code)
    allowed_controls = "\n\r\t" if multiline else ""
    if any((ord(ch) < 32 and ch not in allowed_controls) or ord(ch) == 127 for ch in value):
        _bad(code)
    try:
        value.encode("utf-8")
    except UnicodeError:
        _bad(code)
    return value


def _identifier(value, code="CODE_GRAPH_INVALID"):
    _text(value, 180, code=code)
    if value.strip() != value:
        _bad(code)
    return value


def _path(value, *, empty=False, code="CODE_GRAPH_INVALID"):
    _text(value, 512, empty=empty, code=code)
    if not value and empty:
        return value
    if value.startswith("/") or "\\" in value or ":" in value or value.strip() != value:
        _bad(code)
    if any(part in {"", ".", ".."} for part in value.split("/")):
        _bad(code)
    return value


def _integer(value, maximum, minimum=0, *, nullable=False, code="CODE_GRAPH_INVALID"):
    if value is None and nullable:
        return value
    if type(value) is not int or not minimum <= value <= maximum:
        _bad(code)
    return value


def _array(value, maximum, code="CODE_GRAPH_INVALID"):
    if not isinstance(value, list) or len(value) > maximum:
        _bad(code)
    return value


def _sha(value, code="CODE_GRAPH_INVALID"):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        _bad(code)
    return value


def _timestamp(value):
    _text(value, 64)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _bad()
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _bad()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def strict_json(raw):
    def reject_constant(value):
        raise ValueError("nonfinite")
    try:
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError, TypeError):
        _bad()


def canonical_bytes(value):
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (ValueError, UnicodeError, RecursionError, TypeError):
        _bad()


def validate_snapshot(snapshot):
    """Validate a normalized imported graph without interpreting source content."""
    _object(snapshot, {"schema_version", "application", "source", "generator", "coverage", "nodes", "edges"})
    if snapshot["schema_version"] != SCHEMA_VERSION:
        _bad()
    _text(snapshot["application"], 200)
    source = _object(snapshot["source"], {"kind", "revision", "label", "captured_at"}, {"artifact_sha256s", "provenance"})
    if source["kind"] != "local_snapshot":
        _bad()
    _text(source["revision"], 200)
    _text(source["label"], 200)
    _timestamp(source["captured_at"])
    if "artifact_sha256s" in source:
        hashes = _object(source["artifact_sha256s"], {"raw_facts", "module_graph"})
        for value in hashes.values():
            _sha(value)
    if "provenance" in source:
        limits = {"producer": 120, "profile_commit": 64, "source_kind": 32,
                  "snapshot_id": 200, "revision": 200, "base_revision": 200,
                  "adapter": 120, "language": 40, "root": 512}
        provenance = _object(source["provenance"], set(limits) | {"adapter_revision"})
        for key, limit in limits.items():
            if provenance[key] is None and key in {"revision", "base_revision"}:
                continue
            _text(provenance[key], limit, empty=key == "root")
        _integer(provenance["adapter_revision"], 1000000, nullable=True)
    generator = _object(snapshot["generator"], {"name", "version"})
    _text(generator["name"], 120)
    _text(generator["version"], 120)
    coverage = _object(snapshot["coverage"], {"languages", "files_analyzed", "files_total", "limitations", "excluded"})
    for language in _array(coverage["languages"], 20):
        _text(language, 40)
    if len(set(coverage["languages"])) != len(coverage["languages"]):
        _bad()
    analyzed = _integer(coverage["files_analyzed"], 100000, nullable=True)
    total = _integer(coverage["files_total"], 100000, nullable=True)
    if analyzed is not None and total is not None and analyzed > total:
        _bad()
    for limitation in _array(coverage["limitations"], 50):
        _text(limitation, 500)
    for path in _array(coverage["excluded"], 1000):
        _path(path)
    nodes = _array(snapshot["nodes"], MAX_NODES)
    if not nodes:
        _bad()
    node_ids = set()
    for node in nodes:
        _object(node, {"id", "label", "kind", "path", "line", "end_line", "language", "evidence"}, {"excerpt"})
        node_id = _identifier(node["id"])
        if node_id in node_ids:
            _bad()
        node_ids.add(node_id)
        _text(node["label"], 200)
        if not isinstance(node["kind"], str) or not isinstance(node["evidence"], str) or node["kind"] not in NODE_KINDS or node["evidence"] not in EVIDENCE_LABELS:
            _bad()
        _path(node["path"], empty=node["kind"] == "external")
        if node["line"] is None or node["end_line"] is None:
            if node["line"] is not None or node["end_line"] is not None or node["kind"] not in {"module", "component", "external"}:
                _bad()
        else:
            _integer(node["line"], 100000000, 1)
            _integer(node["end_line"], 100000000, node["line"])
        _text(node["language"], 40)
        if "excerpt" in node:
            _text(node["excerpt"], 4000, empty=True, multiline=True)
    edge_ids = set()
    for edge in _array(snapshot["edges"], MAX_EDGES):
        _object(edge, {"id", "source", "target", "kind", "path", "line", "evidence"})
        edge_id = _identifier(edge["id"])
        if edge_id in edge_ids:
            _bad()
        edge_ids.add(edge_id)
        if not isinstance(edge["source"], str) or not isinstance(edge["target"], str) or edge["source"] not in node_ids or edge["target"] not in node_ids:
            _bad()
        if not isinstance(edge["kind"], str) or not isinstance(edge["evidence"], str) or edge["kind"] not in EDGE_KINDS or edge["evidence"] not in EVIDENCE_LABELS:
            _bad()
        _path(edge["path"])
        _integer(edge["line"], 100000000, 1)
    if len(canonical_bytes(snapshot)) > MAX_BODY_BYTES:
        _bad("CODE_INPUT_TOO_LARGE", 413)
    return snapshot


def validate_import(value):
    _object(value, {"application_id", "snapshot"})
    if not isinstance(value["application_id"], str):
        _bad()
    try:
        application_id = str(uuid.UUID(value["application_id"]))
    except ValueError:
        _bad()
    return application_id, validate_snapshot(value["snapshot"])


def validate_link(value, node_ids):
    code = "CODE_LINK_INVALID"
    _object(value, {"node_id", "type", "title", "description", "reference", "status"}, code=code)
    if not isinstance(value["node_id"], str) or value["node_id"] not in node_ids:
        _bad(code)
    if not isinstance(value["type"], str) or not isinstance(value["status"], str) or value["type"] not in LINK_TYPES or value["status"] not in {"unreviewed", "reviewed"}:
        _bad(code)
    _text(value["title"], 200, code=code)
    _text(value["description"], 4000, empty=True, multiline=True, code=code)
    _text(value["reference"], 1000, empty=True, code=code)
    return value


def validate_explanation(response, node_ids):
    code = "CODE_EXPLANATION_INVALID"
    _object(response, {"summary", "observations", "unknowns"}, code=code)
    _text(response["summary"], 4000, multiline=True, code=code)
    for observation in _array(response["observations"], 10, code=code):
        _object(observation, {"text", "node_ids"}, code=code)
        _text(observation["text"], 1000, multiline=True, code=code)
        refs = _array(observation["node_ids"], 20, code=code)
        if not refs or any(not isinstance(ref, str) or ref not in node_ids for ref in refs) or len(set(refs)) != len(refs):
            _bad(code)
    for unknown in _array(response["unknowns"], 10, code=code):
        _text(unknown, 500, multiline=True, code=code)
    return response


def _record(row):
    result = dict(zip(("id", "application_id", "assessment_id", "application_name", "source_revision", "source_label", "generator_name", "generator_version", "node_count", "edge_count", "sha256", "created_at"), row))
    result["created_at"] = result["created_at"].isoformat()
    result["provenance"] = "imported"
    return result


def _link(row):
    result = dict(zip(("id", "node_id", "type", "title", "description", "reference", "status", "author", "created_at"), row))
    result["created_at"] = result["created_at"].isoformat()
    return result


def _explanation(row):
    result = dict(zip(("id", "node_id", "model", "question", "input_sha256", "source_revision", "response", "review_state", "created_at", "input_context"), row))
    result["created_at"] = result["created_at"].isoformat()
    return result


def _markdown(value):
    # Source content is plain text in exports; it cannot inject Markdown links,
    # images or raw HTML that could load a remote resource when previewed.
    return re.sub(r"([\\`*_{}\[\]()#+.!|>~-])", r"\\\1", html.escape(str(value), quote=False)).replace("\n", " ").replace("\r", " ")


def render_export(detail):
    record, snapshot = detail["record"], detail["snapshot"]
    esc = _markdown
    lines = ["# KALIL/SEC — Code & Architecture Review", "",
             "## Source and provenance", "",
             "- Application: " + esc(record["application_name"]),
             "- Assessment reference: " + esc(record["assessment_id"]),
             "- Snapshot reference: " + esc(record["id"]),
             "- Source revision supplied by importer: " + esc(record["source_revision"]),
             "- Canonical imported graph SHA-256: " + record["sha256"],
             "- Producer: " + esc(record["generator_name"] + " " + record["generator_version"]),
             "- Captured: " + esc(snapshot["source"]["captured_at"]),
             "- Imported: " + esc(record["created_at"]), "",
             "Imported graph labels are producer assertions. They do not establish runtime behavior, enforced permissions or a confirmed finding.", "",
             "## Coverage and limitations", "",
             "- Languages: " + esc(", ".join(snapshot["coverage"]["languages"])),
             "- Files analyzed: " + esc(snapshot["coverage"]["files_analyzed"] if snapshot["coverage"]["files_analyzed"] is not None else "Unknown"),
             "- Files inventoried: " + esc(snapshot["coverage"]["files_total"] if snapshot["coverage"]["files_total"] is not None else "Unknown"),
             "- Graph: " + str(record["node_count"]) + " nodes / " + str(record["edge_count"]) + " edges"]
    lines += ["- " + esc(item) for item in snapshot["coverage"]["limitations"]]
    if snapshot["coverage"]["excluded"]:
        lines += ["", "Excluded paths:", ""] + ["- " + esc(item) for item in snapshot["coverage"]["excluded"]]
    lines += ["", "## Components", "", "| Reference | Component | Source | Producer assertion |", "| --- | --- | --- | --- |"]
    for node in snapshot["nodes"]:
        location = node["path"] + (":" + str(node["line"]) if node["path"] and node["line"] is not None else "")
        lines.append("| " + " | ".join(esc(value) for value in (node["id"], node["label"], location or "External / no captured source", node["evidence"])) + " |")
    lines += ["", "## Imported relationships", "", "| Source | Relationship | Target | Source reference |", "| --- | --- | --- | --- |"]
    for edge in snapshot["edges"]:
        lines.append("| " + " | ".join(esc(value) for value in (edge["source"], edge["kind"], edge["target"], edge["path"] + ":" + str(edge["line"]))) + " |")
    lines += ["", "## Workflow and evidence links", ""]
    if not detail["links"]:
        lines.append("No workflow or evidence links recorded.")
    for item in detail["links"]:
        lines += ["### " + esc(item["title"]), "", "- Link ID: " + esc(item["id"]),
                  "- Component: " + esc(item["node_id"]), "- Type: " + esc(item["type"]),
                  "- Review status: " + esc(item["status"]), "- Recorded by: " + esc(item["author"]),
                  "- Recorded at: " + esc(item["created_at"]), "- Reference: " + esc(item["reference"] or "Not supplied"),
                  "", esc(item["description"] or "No description supplied."), ""]
    lines += ["", "## AI explanations — unreviewed drafts", ""]
    if not detail.get("explanations"):
        lines.append("No AI explanation recorded.")
    for item in detail.get("explanations", []):
        lines += ["### Draft " + esc(item["id"]), "", "- Component: " + esc(item["node_id"]),
                  "- Configured model: " + esc(item["model"]), "- Input SHA-256: " + esc(item["input_sha256"]),
                  "- Source revision: " + esc(item["source_revision"]), "- Created: " + esc(item["created_at"]),
                  "- Review state: unreviewed", "", "Question: " + esc(item["question"]), "", esc(item["response"]["summary"]), ""]
        for observation in item["response"]["observations"]:
            lines.append("- " + esc(observation["text"]) + " — source nodes: " + esc(", ".join(observation["node_ids"])))
        for unknown in item["response"]["unknowns"]:
            lines.append("- Unresolved: " + esc(unknown))
    lines += ["", "This export is a source-comprehension and evidence-linking record. It does not assert that tests were executed or vulnerabilities confirmed.", ""]
    return "\n".join(lines)


class ExplorerRepository:
    def __init__(self, scoped_connection, require_role, audit):
        self.scoped_connection, self.require_role, self.audit = scoped_connection, require_role, audit

    @contextmanager
    def connection(self, org, subject, write=False):
        try:
            with self.scoped_connection(org) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('kalisec.code_subject', %s, true)", (subject,))
                self.require_role(conn, org, subject, write=write)
                yield conn
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "CODE_STORAGE_UNAVAILABLE") from None

    def authorize(self, org, subject, write=False):
        with self.connection(org, subject, write=write):
            pass

    def list_snapshots(self, org, subject):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + RECORD_COLUMNS + " FROM architecture.snapshots WHERE organization_id=%s AND owner_subject=%s ORDER BY created_at DESC,id LIMIT 101", (org, subject))
                rows = cur.fetchall()
                return {"snapshots": [_record(row) for row in rows[:100]], "truncated": len(rows) > 100}

    def ingest(self, org, subject, application_id, snapshot):
        snapshot = validate_snapshot(snapshot)
        raw = canonical_bytes(snapshot)
        digest = hashlib.sha256(raw).hexdigest()
        with self.connection(org, subject, write=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT project_id::text,name FROM assessment.applications WHERE organization_id=%s AND id=%s", (org, application_id))
                app = cur.fetchone()
                if app is None:
                    raise HTTPException(404, "CODE_APPLICATION_NOT_FOUND")
                cur.execute("""INSERT INTO architecture.snapshots
                    (organization_id,owner_subject,application_id,assessment_id,application_name,
                     source_revision,source_label,generator_name,generator_version,node_count,edge_count,
                     content_sha256,original_json,snapshot_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                    ON CONFLICT (organization_id,owner_subject,application_id,content_sha256)
                    DO NOTHING RETURNING """ + RECORD_COLUMNS,
                    (org, subject, application_id, app[0], app[1], snapshot["source"]["revision"],
                     snapshot["source"]["label"], snapshot["generator"]["name"], snapshot["generator"]["version"],
                     len(snapshot["nodes"]), len(snapshot["edges"]), digest, raw, raw.decode("utf-8")))
                row = cur.fetchone()
                if row is None:
                    cur.execute("SELECT " + RECORD_COLUMNS + " FROM architecture.snapshots WHERE organization_id=%s AND owner_subject=%s AND application_id=%s AND content_sha256=%s", (org, subject, application_id, digest))
                    row = cur.fetchone()
                    if row is None:
                        raise HTTPException(503, "CODE_STORAGE_UNAVAILABLE")
                    return {"record": _record(row), "duplicate": True}
                record = _record(row)
                self.audit(cur, org, subject, "code_explorer.snapshot.imported", record["id"])
                return {"record": record, "duplicate": False}

    def _detail(self, cur, org, subject, snapshot_id, lock=False):
        if lock:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('kalisec-code-snapshot'),hashtext(%s))", (str(snapshot_id),))
        cur.execute("SELECT " + RECORD_COLUMNS + ",snapshot_json FROM architecture.snapshots WHERE organization_id=%s AND owner_subject=%s AND id=%s", (org, subject, snapshot_id))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "CODE_SNAPSHOT_NOT_FOUND")
        record = _record(row[:12])
        snapshot = row[12]
        cur.execute("SELECT " + LINK_COLUMNS + " FROM architecture.context_links WHERE organization_id=%s AND owner_subject=%s AND snapshot_id=%s ORDER BY created_at,id", (org, subject, snapshot_id))
        links = [_link(item) for item in cur.fetchall()]
        cur.execute("SELECT " + EXPLANATION_COLUMNS + " FROM architecture.explanations WHERE organization_id=%s AND owner_subject=%s AND snapshot_id=%s ORDER BY created_at,id", (org, subject, snapshot_id))
        explanations = [_explanation(item) for item in cur.fetchall()]
        return {"record": record, "snapshot": snapshot, "links": links, "explanations": explanations}

    def detail(self, org, subject, snapshot_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                return self._detail(cur, org, subject, snapshot_id)

    def add_link(self, org, subject, snapshot_id, payload):
        with self.connection(org, subject, write=True) as conn:
            with conn.cursor() as cur:
                detail = self._detail(cur, org, subject, snapshot_id, lock=True)
                validate_link(payload, {node["id"] for node in detail["snapshot"]["nodes"]})
                if len(detail["links"]) >= MAX_LINKS:
                    raise HTTPException(409, "CODE_LINK_LIMIT")
                cur.execute("""INSERT INTO architecture.context_links
                    (organization_id,owner_subject,snapshot_id,node_id,link_type,title,description,reference,review_state,author_subject)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING """ + LINK_COLUMNS,
                    (org, subject, snapshot_id, payload["node_id"], payload["type"], payload["title"],
                     payload["description"], payload["reference"], payload["status"], subject))
                link = _link(cur.fetchone())
                self.audit(cur, org, subject, "code_explorer.link.recorded", link["id"])
                return {"link": link}

    def save_explanation(self, org, subject, snapshot_id, node_id, model, question, input_sha256, response, input_json):
        with self.connection(org, subject, write=True) as conn:
            with conn.cursor() as cur:
                detail = self._detail(cur, org, subject, snapshot_id, lock=True)
                node_ids = {node["id"] for node in detail["snapshot"]["nodes"]}
                if not isinstance(node_id, str) or node_id not in node_ids:
                    _bad("CODE_EXPLANATION_INVALID")
                _text(model, 120, code="CODE_EXPLANATION_INVALID")
                _text(question, 500, multiline=True, code="CODE_EXPLANATION_INVALID")
                _sha(input_sha256, code="CODE_EXPLANATION_INVALID")
                _text(input_json, 12000, multiline=True, code="CODE_EXPLANATION_INVALID")
                if len(input_json.encode("utf-8")) > 12000 or hashlib.sha256(input_json.encode("utf-8")).hexdigest() != input_sha256:
                    _bad("CODE_EXPLANATION_INVALID")
                input_value = strict_json(input_json)
                if (not isinstance(input_value, dict)
                        or input_value.get("source_revision") != detail["record"]["source_revision"]
                        or input_value.get("selected_node_id") != node_id
                        or input_value.get("question") != question.strip()
                        or not isinstance(input_value.get("nodes"), list)):
                    _bad("CODE_EXPLANATION_INVALID")
                supplied_ids = []
                for supplied in input_value["nodes"]:
                    if not isinstance(supplied, dict) or not isinstance(supplied.get("id"), str) or supplied["id"] not in node_ids:
                        _bad("CODE_EXPLANATION_INVALID")
                    supplied_ids.append(supplied["id"])
                if node_id not in supplied_ids or len(supplied_ids) != len(set(supplied_ids)):
                    _bad("CODE_EXPLANATION_INVALID")
                validate_explanation(response, set(supplied_ids))
                if len(detail["explanations"]) >= MAX_EXPLANATIONS:
                    raise HTTPException(409, "CODE_EXPLANATION_LIMIT")
                cur.execute("""INSERT INTO architecture.explanations
                    (organization_id,owner_subject,snapshot_id,node_id,model,question,input_sha256,source_revision,response_json,input_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s) RETURNING """ + EXPLANATION_COLUMNS,
                    (org, subject, snapshot_id, node_id, model, question, input_sha256,
                     detail["record"]["source_revision"], json.dumps(response, ensure_ascii=False), input_json))
                result = _explanation(cur.fetchone())
                self.audit(cur, org, subject, "code_explorer.explanation.saved", result["id"])
                return {"explanation": result}

    def export(self, org, subject, snapshot_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                detail = self._detail(cur, org, subject, snapshot_id)
                self.audit(cur, org, subject, "code_explorer.snapshot.exported", str(snapshot_id))
                return render_export(detail)


async def read_json_request(request, maximum=MAX_BODY_BYTES):
    if request.headers.get("x-kalisec-request") != "1":
        _bad("CODE_REQUEST_HEADER_REQUIRED", 403)
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        _bad("CODE_CONTENT_TYPE_REQUIRED", 415)
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            count = int(declared)
        except ValueError:
            _bad()
        if count < 0:
            _bad()
        if count > maximum:
            _bad("CODE_INPUT_TOO_LARGE", 413)
    async def consume():
        payload = bytearray()
        async for part in request.stream():
            if len(payload) + len(part) > maximum:
                _bad("CODE_INPUT_TOO_LARGE", 413)
            payload.extend(part)
        return strict_json(payload)
    try:
        return await asyncio.wait_for(consume(), timeout=30)
    except asyncio.TimeoutError:
        _bad("CODE_UPLOAD_TIMEOUT", 408)


def private_json(value, status_code=200):
    return JSONResponse(jsonable_encoder(value), status_code=status_code, headers=PRIVATE_HEADERS)


def install_code_explorer(app):
    from app import scoped_connection, tenant_context, require_portal_role, portal_audit
    repository = ExplorerRepository(scoped_connection, require_portal_role, portal_audit)

    @app.middleware("http")
    async def code_private_headers(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/code-explorer/"):
            for key, value in PRIVATE_HEADERS.items():
                response.headers[key] = value
        return response

    @app.get("/api/code-explorer/snapshots")
    def list_snapshots(ctx=Depends(tenant_context)):
        return private_json(repository.list_snapshots(*ctx))

    @app.post("/api/code-explorer/snapshots")
    async def import_snapshot(request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx, True)
        payload = await read_json_request(request)
        application_id, snapshot = validate_import(payload)
        result = await run_in_threadpool(repository.ingest, *ctx, application_id, snapshot)
        return private_json(result, 200 if result["duplicate"] else 201)

    @app.get("/api/code-explorer/snapshots/{snapshot_id}")
    def get_snapshot(snapshot_id: uuid.UUID, ctx=Depends(tenant_context)):
        return private_json(repository.detail(*ctx, snapshot_id))

    @app.post("/api/code-explorer/snapshots/{snapshot_id}/links")
    async def add_link(snapshot_id: uuid.UUID, request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx, True)
        payload = await read_json_request(request, 32768)
        return private_json(await run_in_threadpool(repository.add_link, *ctx, snapshot_id, payload), 201)

    @app.get("/api/code-explorer/snapshots/{snapshot_id}/export")
    def export_snapshot(snapshot_id: uuid.UUID, ctx=Depends(tenant_context)):
        content = repository.export(*ctx, snapshot_id)
        return Response(content, media_type="text/markdown", headers={**PRIVATE_HEADERS,
            "Content-Disposition": 'attachment; filename="code-architecture-review.md"'})

    return repository
