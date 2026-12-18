"""Immutable imported evidence, explicit context and durable private review jobs.

All imported HTTP messages are data. This module never sends a request to an
imported address, executes a tool, or changes an assessment finding.
"""
import base64
import binascii
import hashlib
import html
import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from code_explorer import canonical_bytes, private_json, read_json_request, strict_json

SCHEMA_VERSION = "kalisec.context.v1"
MAX_XML = 4 * 1024 * 1024
MAX_UPLOAD = 6 * 1024 * 1024
MAX_MANIFEST = 12000
PRIVATE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
ARTIFACT_COLUMNS = "id::text,application_id::text,assessment_id::text,label,content_sha256,item_count,created_at,parser_version"
ARTIFACT_FIELDS = ("id", "application_id", "assessment_id", "label", "sha256", "item_count", "created_at", "parser_version")
CONTEXT_COLUMNS = "id::text,application_id::text,assessment_id::text,operation_id::text,title,role_label,workflow_step,created_at,manifest_sha256"
CONTEXT_FIELDS = ("id", "application_id", "assessment_id", "operation_id", "title", "role_label", "workflow_step", "created_at", "manifest_sha256")
JOB_COLUMNS = "id::text,context_id::text,title,status,stage,error_code,attempts,created_at,updated_at,review_id::text,started_at,finished_at"
JOB_FIELDS = ("id", "context_id", "title", "status", "stage", "error_code", "attempts", "created_at", "updated_at", "review_id", "started_at", "finished_at")
REVIEW_COLUMNS = "id::text,response_json,model,input_sha256,profile_version,created_at,review_state,input_json::jsonb"
REVIEW_FIELDS = ("id", "response", "model", "input_sha256", "profile_version", "created_at", "review_state", "input_json")


def _bad(code="EVIDENCE_REQUEST_INVALID", status=422):
    raise HTTPException(status, code)


def _uuid(value):
    if not isinstance(value, (str, uuid.UUID)):
        _bad()
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        _bad()


def _text(value, maximum, empty=False, multiline=False):
    if not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip()):
        _bad()
    if any((ord(c) < 32 and not (multiline and c in "\r\n\t")) or ord(c) == 127 for c in value):
        _bad()
    try:
        value.encode("utf-8")
    except UnicodeError:
        _bad()
    return value.strip()


def _exact(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        _bad()


def _decode(raw):
    try:
        return strict_json(raw)
    except HTTPException:
        _bad("EVIDENCE_DATA_INVALID")


def _row(row, fields):
    out = dict(zip(fields, row))
    for key, value in out.items():
        if isinstance(value, datetime):
            out[key] = value.isoformat()
    return out


def validate_upload(payload):
    _exact(payload, {"application_id", "label", "xml_base64", "idempotency_key"})
    encoded = payload["xml_base64"]
    if not isinstance(encoded, str) or len(encoded) > ((MAX_XML + 2) // 3) * 4:
        _bad("EVIDENCE_UPLOAD_LIMIT", 413)
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, UnicodeError, binascii.Error):
        _bad("EVIDENCE_XML_INVALID")
    if not 1 <= len(raw) <= MAX_XML:
        _bad("EVIDENCE_UPLOAD_LIMIT", 413)
    value = {"application_id": _uuid(payload["application_id"]),
             "label": _text(payload["label"], 200),
             "idempotency_key": _uuid(payload["idempotency_key"]), "raw": raw}
    value["request_sha256"] = hashlib.sha256(canonical_bytes({
        "application_id": value["application_id"], "label": value["label"],
        "sha256": hashlib.sha256(raw).hexdigest()})).hexdigest()
    return value


def validate_context(payload):
    required = {"operation_id", "title", "role_label", "workflow_step", "expected_behavior",
                "policy_reference", "scenario_id", "evidence_ids", "source_selection", "idempotency_key"}
    extra = {"document_selection", "reference_question"}
    if not isinstance(payload, dict) or set(payload) not in (required, required | extra):
        _bad()
    result = {"operation_id": _uuid(payload["operation_id"]),
              "idempotency_key": _uuid(payload["idempotency_key"])}
    for key, maximum in (("title", 200), ("role_label", 120), ("workflow_step", 200),
                         ("expected_behavior", 1500), ("policy_reference", 500)):
        result[key] = _text(payload[key], maximum, empty=key != "title", multiline=key == "expected_behavior")
    result["scenario_id"] = None if payload["scenario_id"] is None else _uuid(payload["scenario_id"])
    ids = payload["evidence_ids"]
    if not isinstance(ids, list) or len(ids) > 4:
        _bad()
    result["evidence_ids"] = [_uuid(item) for item in ids]
    if len(set(result["evidence_ids"])) != len(ids):
        _bad()
    result["source_selection"] = None
    source = payload["source_selection"]
    if source is not None:
        _exact(source, {"snapshot_id", "node_id", "question"})
        result["source_selection"] = {"snapshot_id": _uuid(source["snapshot_id"]),
            "node_id": _text(source["node_id"], 180), "question": _text(source["question"], 500)}
    if "document_selection" in payload:
        from integrations.report_context import validate_selection, text, MAX_QUESTION
        result["document_selection"] = validate_selection(payload["document_selection"])
        result["reference_question"] = text(payload["reference_question"], MAX_QUESTION, multiline=True)
    return result


def build_manifest(operation, declared, evidence, source_evidence=(), source_revision=None):
    """Snapshot explicit associations; no target requests or invented values."""
    from .burp_xml import redact_text, sanitize_target
    op = dict(operation)
    for key in ("name", "source"):
        op[key] = redact_text(str(op.get(key) or ""))
    op["path"] = sanitize_target(op["path"])
    op["reference_id"] = "operation:" + op["id"]
    op["definition_coverage"] = "Inventory metadata only; full schemas and examples are not retained."
    contextual = {key: declared[key] for key in ("title", "role_label", "workflow_step", "expected_behavior", "policy_reference", "scenario_id")}
    contextual["association"] = "Assessor-declared; not independently verified."
    contextual["source_selection"] = declared["source_selection"]
    contextual["source_revision"] = source_revision
    selected = []
    limitations = ["Imported captures are observations supplied by an assessor; authenticity, deployment identity and role are not independently established.",
                  "Common credentials are redacted from HTTP previews. User notes and selected source may still contain sensitive data."]
    for item in evidence:
        value = {key: item[key] for key in ("id", "artifact_id", "artifact_sha256", "index", "method", "path", "status", "captured_at", "request_sha256", "response_sha256", "request_preview", "response_preview", "limitations")}
        value["reference_id"] = "evidence:" + value["id"]
        value["request_preview_truncated"] = "request_preview_truncated" in value["limitations"]
        value["response_preview_truncated"] = "response_preview_truncated" in value["limitations"]
        selected.append(value)
        # A path-template match remains an assessor association, never a claim
        # that the captured record proves runtime equivalence or authorization.
        template = re.escape(operation["path"].split("?", 1)[0])
        template = re.sub(r"\\\{[^{}]+\\\}", "[^/]+", template)
        if value["method"] != operation["method"] or re.fullmatch(template, value["path"].split("?", 1)[0]) is None:
            limitations.append("Evidence " + value["id"] + " does not match the selected operation method/path template; association needs review.")
    ranges = [dict(item) for item in source_evidence]
    missing = ["Full API parameter schemas, request/response definitions and examples were not retained by the existing inventory import."]
    for key, message in (("role_label", "Role label is missing."), ("workflow_step", "Workflow step is missing."),
                         ("expected_behavior", "Expected application behavior is missing."), ("policy_reference", "Policy reference is missing.")):
        if not declared[key]:
            missing.append(message)
    if not selected:
        missing.append("No request/response evidence has been selected.")
    if not ranges:
        missing.append("No captured source ranges are supplied.")
    manifest = {"schema_version": SCHEMA_VERSION, "operation": op, "declared_context": contextual,
                "evidence": selected, "source_evidence": ranges, "missing_context": missing,
                "limitations": limitations, "references": [],
                "coverage": {"evidence_records_selected": len(selected), "source_ranges_selected": len(ranges),
                             "source_ranges_supplied": len(ranges), "http_preview_truncations":
                             sum(int(x["request_preview_truncated"]) + int(x["response_preview_truncated"]) for x in selected)}}
    def refs():
        result = [{"id": op["reference_id"], "kind": "operation", "label": (op["method"] + " " + op["path"])[:200]}]
        if declared["expected_behavior"] or declared["policy_reference"]:
            result.append({"id": "policy:" + op["id"], "kind": "policy", "label": "Assessor-declared policy expectation"})
        result += [{"id": item["reference_id"], "kind": "evidence", "label": "Imported record " + str(item["index"])} for item in selected]
        result += [{"id": item["id"], "kind": "source", "label": (item["path"] + ":" + str(item["start_line"]) + "-" + str(item["end_line"]))[:200]} for item in manifest["source_evidence"]]
        manifest["references"] = result
    refs()
    # Preserve complete normalized record identity while shortening only the
    # display preview. Source ranges are kept exact, or explicitly omitted.
    while len(canonical_bytes(manifest)) > MAX_MANIFEST:
        choices = [(len(item[key]), item, key) for item in selected for key in ("request_preview", "response_preview") if len(item[key]) > 100]
        if choices:
            _, item, key = max(choices, key=lambda x: x[0])
            item[key] = item[key][:max(100, len(item[key]) // 2)]
            item[key + "_truncated"] = True
            manifest["coverage"]["http_preview_truncations"] = sum(int(x["request_preview_truncated"]) + int(x["response_preview_truncated"]) for x in selected)
        elif manifest["source_evidence"]:
            manifest["source_evidence"].pop()
            manifest["coverage"]["source_ranges_supplied"] = len(manifest["source_evidence"])
            refs()
            if "Selected source ranges were omitted to respect the context byte limit." not in limitations:
                limitations.append("Selected source ranges were omitted to respect the context byte limit.")
            if not manifest["source_evidence"]:
                missing.append("Selected source was omitted from this bounded model context.")
        else:
            _bad("EVIDENCE_CONTEXT_LIMIT", 413)
    return manifest


def render_export(detail):
    """Inert Markdown dossier; imported strings are HTML/Markdown escaped."""
    def esc(value):
        text = html.escape(str(value), quote=True)
        return re.sub(r"([\\`*_{}\[\]()#+!|>])", r"\\\1", text)
    context, manifest = detail["context"], detail["manifest"]
    lines = ["# Assessment context and evidence dossier", "", "Context: " + esc(context["title"]),
             "", "Context ID: " + context["id"], "Manifest SHA-256: " + context["manifest_sha256"],
             "", "This dossier contains supplied evidence and unreviewed analysis. It is not a final security report.",
             "", "## Operation and declared context", ""]
    op = manifest["operation"]
    lines += [esc(op["method"] + " " + op["path"]), "", "- Operation ID: " + op["id"],
              "- Application ID: " + op["application_id"], "- Assessment ID: " + op["assessment_id"]]
    for key in ("role_label", "workflow_step", "expected_behavior", "policy_reference", "scenario_id"):
        lines += ["- " + key.replace("_", " ").capitalize() + ": " + esc(manifest["declared_context"].get(key) or "Not supplied")]
    lines += ["", "## Selected evidence", ""]
    for record in manifest["evidence"]:
        lines += ["### Record " + esc(record["id"]), "", "- Imported item: " + str(record["index"]),
                  "- Artifact SHA-256: " + record["artifact_sha256"], "- Request SHA-256: " + record["request_sha256"],
                  "- Response SHA-256: " + record["response_sha256"], "- Capture time: " + esc(record.get("captured_at") or "Not supplied"),
                  "- Method/path: " + esc(record["method"] + " " + record["path"]), "- Response status: " + esc(record.get("status")), ""]
        for key in ("request_preview", "response_preview"):
            lines += [key.replace("_", " ").capitalize() + ":", "", esc(record[key]), ""]
        for limitation in record["limitations"]:
            lines.append("- Limitation: " + esc(limitation))
    lines += ["", "## Captured source references", ""]
    for source in manifest["source_evidence"]:
        lines += ["### " + esc(source["id"]), "", "- " + esc(source["path"]) + ": " + str(source["start_line"]) + "–" + str(source["end_line"]),
                  "- File SHA-256: " + source["file_sha256"], "- Truncated range: " + str(bool(source.get("truncated"))).lower(),
                  "", esc(source["text"]), ""]
    if manifest.get("document_evidence"):
        lines += ["", "## Reviewed historical PDF references", "",
                  "Reference question: " + esc(manifest["declared_context"].get("reference_question", "")), ""]
        for document in manifest["document_evidence"]:
            lines += ["### " + esc(document["title"]) + " — PDF page " + str(document["page_number"]), "",
                      "- Reference: " + esc(document["reference_id"]),
                      "- Original PDF SHA-256: " + document["document_sha256"],
                      "- Page-text SHA-256: " + document["page_sha256"],
                      "- Selected characters (zero-based, end excluded): " + str(document["start_char"]) + "–" + str(document["end_char"]),
                      "- Excerpt SHA-256: " + document["excerpt_sha256"],
                      "- Reviewed at context creation: " + esc(document["reviewed_at"]),
                      "", esc(document["text"]), ""]
    lines += ["", "## Reference catalog and coverage", ""]
    for reference in manifest["references"]:
        lines.append("- " + esc(reference["id"]) + " — " + esc(reference["kind"]) + ": " + esc(reference["label"]))
    for name, value in manifest["coverage"].items():
        lines.append("- " + name.replace("_", " ").capitalize() + ": " + str(value))
    lines += ["", "## Missing context and limitations", ""]
    lines += ["- " + esc(item) for item in manifest["missing_context"] + manifest["limitations"]]
    lines += ["", "## Qwen analysis — unreviewed drafts", ""]
    for review in detail["reviews"]:
        value = review["response"]
        lines += ["### Draft " + review["id"], "", "- Model: " + esc(review["model"]), "- Input SHA-256: " + review["input_sha256"],
                  "- Generation profile: " + esc(review["profile_version"]), "- Created at: " + esc(review["created_at"]),
                  "- Conclusion: " + esc(value["conclusion"]), "", esc(value["summary"]), ""]
        for item in value["observations"]:
            lines.append("- " + esc(item["text"]) + " — references: " + esc(", ".join(item["reference_ids"])))
        for item in value["missing_context"] + value["limitations"]:
            lines.append("- " + esc(item))
    lines += ["", "## Processing history", ""]
    for job in detail["jobs"]:
        lines.append("- " + job["id"] + ": " + esc(job["status"] + " / " + job["stage"]) + "; attempts " + str(job["attempts"]) + ("; " + esc(job["error_code"]) if job["error_code"] else ""))
    return "\n".join(lines) + "\n"


class EvidenceRepository:
    def __init__(self, scoped_connection, require_role, audit, source_repository=None):
        self.scoped_connection, self.require_role, self.audit = scoped_connection, require_role, audit
        self.source_repository = source_repository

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
            _bad("EVIDENCE_STORAGE_UNAVAILABLE", 503)

    def authorize(self, org, subject, write=False):
        with self.connection(org, subject, write):
            pass

    def _lock(self, cur, org, subject):
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('kalisec-evidence-owner'),hashtext(%s))", (org + ":" + subject,))

    def _operation(self, cur, org, operation_id):
        cur.execute("""SELECT o.id::text,o.application_id::text,a.project_id::text,o.operation_name,o.method,o.path,o.imported_from
            FROM assessment.operations o JOIN assessment.applications a ON a.organization_id=o.organization_id AND a.id=o.application_id
            WHERE o.organization_id=%s AND o.id=%s""", (org, operation_id))
        row = cur.fetchone()
        if row is None:
            _bad("EVIDENCE_OPERATION_NOT_FOUND", 404)
        return dict(zip(("id", "application_id", "assessment_id", "name", "method", "path", "source"), row))

    def list_operations(self, org, subject, application_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT o.id::text,o.application_id::text,a.project_id::text,o.operation_name,o.method,o.path,o.imported_from
                    FROM assessment.operations o JOIN assessment.applications a ON a.organization_id=o.organization_id AND a.id=o.application_id
                    WHERE o.organization_id=%s AND o.application_id=%s ORDER BY o.created_at,o.id LIMIT 501""", (org, _uuid(application_id)))
                rows = cur.fetchall()
                return {"operations": [dict(zip(("id", "application_id", "assessment_id", "name", "method", "path", "source"), r)) for r in rows[:500]], "truncated": len(rows) > 500}

    def list_scenarios(self, org, subject, operation_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                operation = self._operation(cur, org, _uuid(operation_id))
                cur.execute("""SELECT id::text,title FROM assessment.plan_candidates WHERE organization_id=%s
                    AND operation_id=%s AND application_id=%s AND project_id=%s ORDER BY id LIMIT 101""",
                    (org, operation["id"], operation["application_id"], operation["assessment_id"]))
                rows = cur.fetchall()
                return {"scenarios": [{"id": r[0], "title": r[1]} for r in rows[:100]], "truncated": len(rows) > 100}

    def list_imports(self, org, subject, application_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + ARTIFACT_COLUMNS + " FROM assessment_context.imports WHERE organization_id=%s AND owner_subject=%s AND application_id=%s ORDER BY created_at DESC,id LIMIT 21", (org, subject, _uuid(application_id)))
                rows = cur.fetchall()
                return {"artifacts": [_row(r, ARTIFACT_FIELDS) for r in rows[:20]], "truncated": len(rows) > 20}

    def ingest(self, org, subject, payload, parser=None):
        from .burp_xml import BurpParseError, parse_isolated
        request = validate_upload(payload)
        # Check idempotency before expensive parsing, then repeat inside the
        # owner lock to make concurrent uploads deterministic.
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + ARTIFACT_COLUMNS + ",request_sha256 FROM assessment_context.imports WHERE organization_id=%s AND owner_subject=%s AND idempotency_key=%s", (org, subject, request["idempotency_key"]))
                old = cur.fetchone()
                if old is not None:
                    if old[-1] != request["request_sha256"]:
                        _bad("EVIDENCE_IDEMPOTENCY_CONFLICT", 409)
                    return {"artifact": _row(old[:-1], ARTIFACT_FIELDS), "duplicate": True}
                cur.execute("SELECT id FROM assessment.applications WHERE organization_id=%s AND id=%s", (org, request["application_id"]))
                if cur.fetchone() is None:
                    _bad("EVIDENCE_APPLICATION_NOT_FOUND", 404)
                cur.execute("SELECT count(*) FROM assessment_context.imports WHERE organization_id=%s AND owner_subject=%s", (org, subject))
                if cur.fetchone()[0] >= 20:
                    _bad("EVIDENCE_IMPORT_LIMIT", 409)
        try:
            parsed = (parser or parse_isolated)(request["raw"])
        except BurpParseError as exc:
            _bad(exc.code, exc.status)
        if not isinstance(parsed, dict) or set(parsed) != {"records", "limitations", "parser_version"} or not isinstance(parsed["records"], list) or not 1 <= len(parsed["records"]) <= 100:
            _bad("EVIDENCE_PARSE_INVALID")
        # Trusted child output still receives strict resource/shape checks.
        if len(canonical_bytes(parsed)) > 2 * 1024 * 1024:
            _bad("EVIDENCE_PARSE_LIMIT", 413)
        _text(parsed["parser_version"], 100)
        if not isinstance(parsed["limitations"], list) or len(parsed["limitations"]) > 20:
            _bad("EVIDENCE_PARSE_INVALID")
        for limitation in parsed["limitations"]:
            _text(limitation, 500)
        record_keys = {"index", "method", "path", "status", "captured_at", "request_sha256", "response_sha256", "request_preview", "response_preview", "limitations"}
        for i, record in enumerate(parsed["records"], 1):
            if not isinstance(record, dict) or set(record) != record_keys or type(record["index"]) is not int or record["index"] != i:
                _bad("EVIDENCE_PARSE_INVALID")
            for key in ("request_sha256", "response_sha256"):
                if not isinstance(record[key], str) or re.fullmatch(r"[0-9a-f]{64}", record[key]) is None:
                    _bad("EVIDENCE_PARSE_INVALID")
            for key in ("request_preview", "response_preview"):
                _text(record[key], 1200, empty=True, multiline=True)
            if not isinstance(record["method"], str) or re.fullmatch(r"[A-Z][A-Z0-9_-]{0,31}", record["method"]) is None:
                _bad("EVIDENCE_PARSE_INVALID")
            _text(record["path"], 2048)
            if record["status"] is not None and (type(record["status"]) is not int or not 100 <= record["status"] <= 599):
                _bad("EVIDENCE_PARSE_INVALID")
            if record["captured_at"] is not None:
                _text(record["captured_at"], 200)
            if not isinstance(record["limitations"], list) or len(record["limitations"]) > 20:
                _bad("EVIDENCE_PARSE_INVALID")
            for limitation in record["limitations"]:
                _text(limitation, 500)
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                self._lock(cur, org, subject)
                cur.execute("SELECT " + ARTIFACT_COLUMNS + ",request_sha256 FROM assessment_context.imports WHERE organization_id=%s AND owner_subject=%s AND idempotency_key=%s", (org, subject, request["idempotency_key"]))
                old = cur.fetchone()
                if old is not None:
                    if old[-1] != request["request_sha256"]:
                        _bad("EVIDENCE_IDEMPOTENCY_CONFLICT", 409)
                    return {"artifact": _row(old[:-1], ARTIFACT_FIELDS), "duplicate": True}
                cur.execute("SELECT project_id::text FROM assessment.applications WHERE organization_id=%s AND id=%s", (org, request["application_id"]))
                app = cur.fetchone()
                if app is None:
                    _bad("EVIDENCE_APPLICATION_NOT_FOUND", 404)
                cur.execute("SELECT count(*) FROM assessment_context.imports WHERE organization_id=%s AND owner_subject=%s", (org, subject))
                if cur.fetchone()[0] >= 20:
                    _bad("EVIDENCE_IMPORT_LIMIT", 409)
                artifact_id = str(uuid.uuid4())
                cur.execute("""INSERT INTO assessment_context.imports(id,organization_id,owner_subject,application_id,assessment_id,label,
                    content_sha256,original_bytes,item_count,parser_version,limitations_json,idempotency_key,request_sha256)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING """ + ARTIFACT_COLUMNS,
                    (artifact_id, org, subject, request["application_id"], app[0], request["label"], hashlib.sha256(request["raw"]).hexdigest(),
                     request["raw"], len(parsed["records"]), parsed["parser_version"], json.dumps(parsed["limitations"], ensure_ascii=False),
                     request["idempotency_key"], request["request_sha256"]))
                artifact = _row(cur.fetchone(), ARTIFACT_FIELDS)
                for record in parsed["records"]:
                    cur.execute("""INSERT INTO assessment_context.records(id,organization_id,owner_subject,artifact_id,application_id,item_index,record_json)
                        VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                        (str(uuid.uuid4()), org, subject, artifact_id, request["application_id"], record["index"], json.dumps(record, ensure_ascii=False)))
                self.audit(cur, org, subject, "assessment_context.evidence.imported", artifact_id)
                return {"artifact": artifact, "duplicate": False}

    def import_detail(self, org, subject, artifact_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + ARTIFACT_COLUMNS + ",limitations_json FROM assessment_context.imports WHERE organization_id=%s AND owner_subject=%s AND id=%s", (org, subject, _uuid(artifact_id)))
                row = cur.fetchone()
                if row is None:
                    _bad("EVIDENCE_IMPORT_NOT_FOUND", 404)
                cur.execute("SELECT id::text,record_json FROM assessment_context.records WHERE organization_id=%s AND owner_subject=%s AND artifact_id=%s ORDER BY item_index", (org, subject, str(artifact_id)))
                records = [{"id": item[0], **item[1]} for item in cur.fetchall()]
                self.audit(cur, org, subject, "assessment_context.evidence.read", str(artifact_id))
                return {"artifact": _row(row[:-1], ARTIFACT_FIELDS), "records": records, "limitations": row[-1]}

    def original(self, org, subject, artifact_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT original_bytes FROM assessment_context.imports WHERE organization_id=%s AND owner_subject=%s AND id=%s", (org, subject, _uuid(artifact_id)))
                row = cur.fetchone()
                if row is None:
                    _bad("EVIDENCE_IMPORT_NOT_FOUND", 404)
                self.audit(cur, org, subject, "assessment_context.evidence.original_exported", str(artifact_id))
                return bytes(row[0])

    def create_context(self, org, subject, payload):
        request = validate_context(payload)
        fingerprint = hashlib.sha256(canonical_bytes({k: v for k, v in request.items() if k != "idempotency_key"})).hexdigest()
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                self._lock(cur, org, subject)
                cur.execute("SELECT " + CONTEXT_COLUMNS + ",request_sha256 FROM assessment_context.contexts WHERE organization_id=%s AND owner_subject=%s AND idempotency_key=%s", (org, subject, request["idempotency_key"]))
                old = cur.fetchone()
                if old is not None:
                    if old[-1] != fingerprint:
                        _bad("EVIDENCE_IDEMPOTENCY_CONFLICT", 409)
                    return {"context": _row(old[:-1], CONTEXT_FIELDS), "duplicate": True}
                operation = self._operation(cur, org, request["operation_id"])
                cur.execute("SELECT count(*) FROM assessment_context.contexts WHERE organization_id=%s AND owner_subject=%s", (org, subject))
                if cur.fetchone()[0] >= 100:
                    _bad("EVIDENCE_CONTEXT_QUOTA", 409)
                if request["scenario_id"] is not None:
                    cur.execute("""SELECT id FROM assessment.plan_candidates WHERE organization_id=%s AND id=%s AND operation_id=%s
                        AND application_id=%s AND project_id=%s""", (org, request["scenario_id"], operation["id"], operation["application_id"], operation["assessment_id"]))
                    if cur.fetchone() is None:
                        _bad("EVIDENCE_SCENARIO_MISMATCH", 422)
                records = []
                for record_id in request["evidence_ids"]:
                    cur.execute("""SELECT r.id::text,r.artifact_id::text,i.content_sha256,r.record_json FROM assessment_context.records r
                        JOIN assessment_context.imports i ON i.organization_id=r.organization_id AND i.owner_subject=r.owner_subject AND i.id=r.artifact_id
                        WHERE r.organization_id=%s AND r.owner_subject=%s AND r.id=%s AND r.application_id=%s""", (org, subject, record_id, operation["application_id"]))
                    row = cur.fetchone()
                    if row is None:
                        _bad("EVIDENCE_RECORD_MISMATCH", 422)
                    records.append({"id": row[0], "artifact_id": row[1], "artifact_sha256": row[2], **row[3]})
                source_ranges, source_revision = [], None
                if request["source_selection"] is not None:
                    source = request["source_selection"]
                    cur.execute("""SELECT source_revision FROM architecture.snapshots WHERE organization_id=%s AND owner_subject=%s
                        AND id=%s AND application_id=%s AND assessment_id=%s""", (org, subject, source["snapshot_id"], operation["application_id"], operation["assessment_id"]))
                    row = cur.fetchone()
                    if row is None or self.source_repository is None:
                        _bad("EVIDENCE_SOURCE_MISMATCH", 422)
                    source_revision = row[0]
                    source_ranges = self.source_repository.source_context(org, subject, source["snapshot_id"], source["node_id"], source["question"])
                manifest = build_manifest(operation, request, records, source_ranges, source_revision)
                if "document_selection" in request:
                    from integrations.report_context import load_excerpts, extend_manifest
                    excerpts = load_excerpts(cur, org, subject, request["document_selection"])
                    manifest = extend_manifest(manifest, excerpts, request["reference_question"])
                raw = canonical_bytes(manifest).decode("utf-8")
                digest = hashlib.sha256(raw.encode()).hexdigest()
                cur.execute("""INSERT INTO assessment_context.contexts(organization_id,owner_subject,application_id,assessment_id,operation_id,
                    scenario_id,title,role_label,workflow_step,manifest_json,manifest_sha256,idempotency_key,request_sha256)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING """ + CONTEXT_COLUMNS,
                    (org, subject, operation["application_id"], operation["assessment_id"], operation["id"], request["scenario_id"], request["title"],
                     request["role_label"], request["workflow_step"], raw, digest, request["idempotency_key"], fingerprint))
                context = _row(cur.fetchone(), CONTEXT_FIELDS)
                self.audit(cur, org, subject, "assessment_context.context.created", context["id"])
                return {"context": context, "duplicate": False}

    def list_contexts(self, org, subject, application_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + CONTEXT_COLUMNS + " FROM assessment_context.contexts WHERE organization_id=%s AND owner_subject=%s AND application_id=%s ORDER BY created_at DESC,id LIMIT 101", (org, subject, _uuid(application_id)))
                rows = cur.fetchall()
                return {"contexts": [_row(r, CONTEXT_FIELDS) for r in rows[:100]], "truncated": len(rows) > 100}

    def _context(self, cur, org, subject, context_id):
        cur.execute("SELECT " + CONTEXT_COLUMNS + ",manifest_json::jsonb FROM assessment_context.contexts WHERE organization_id=%s AND owner_subject=%s AND id=%s", (org, subject, _uuid(context_id)))
        row = cur.fetchone()
        if row is None:
            _bad("EVIDENCE_CONTEXT_NOT_FOUND", 404)
        return _row(row[:-1], CONTEXT_FIELDS), row[-1]

    def context_detail(self, org, subject, context_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                context, manifest = self._context(cur, org, subject, context_id)
                cur.execute("SELECT " + REVIEW_COLUMNS + " FROM assessment_context.reviews WHERE organization_id=%s AND owner_subject=%s AND context_id=%s ORDER BY created_at,id", (org, subject, str(context_id)))
                reviews = [_row(r, REVIEW_FIELDS) for r in cur.fetchall()]
                cur.execute("SELECT " + JOB_COLUMNS + " FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s AND context_id=%s ORDER BY created_at,id", (org, subject, str(context_id)))
                jobs = [_row(r, JOB_FIELDS) for r in cur.fetchall()]
                self.audit(cur, org, subject, "assessment_context.context.read", str(context_id))
                return {"context": context, "manifest": manifest, "manifest_sha256": context["manifest_sha256"], "reviews": reviews, "jobs": jobs}

    def export(self, org, subject, context_id):
        detail = self.context_detail(org, subject, context_id)
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                self.audit(cur, org, subject, "assessment_context.context.exported", str(context_id))
        return render_export(detail)

    def enqueue_review(self, org, subject, context_id, payload):
        _exact(payload, {"idempotency_key"})
        key = _uuid(payload["idempotency_key"])
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                self._lock(cur, org, subject)
                context, _ = self._context(cur, org, subject, context_id)
                cur.execute("SELECT " + JOB_COLUMNS + " FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s AND idempotency_key=%s", (org, subject, key))
                old = cur.fetchone()
                if old is not None:
                    job = _row(old, JOB_FIELDS)
                    if job["context_id"] != str(context_id):
                        _bad("EVIDENCE_IDEMPOTENCY_CONFLICT", 409)
                    return {"job": job, "duplicate": True}
                cur.execute("SELECT count(*),count(*) FILTER(WHERE status IN ('queued','running')) FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s", (org, subject))
                total, pending = cur.fetchone()
                if total >= 100 or pending >= 2:
                    _bad("EVIDENCE_JOB_LIMIT", 409)
                cur.execute("""INSERT INTO assessment_context.jobs(organization_id,owner_subject,context_id,title,idempotency_key)
                    VALUES(%s,%s,%s,%s,%s) RETURNING """ + JOB_COLUMNS, (org, subject, str(context_id), context["title"], key))
                job = _row(cur.fetchone(), JOB_FIELDS)
                self.audit(cur, org, subject, "assessment_context.review.queued", job["id"])
                return {"job": job, "duplicate": False}

    def list_jobs(self, org, subject):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + JOB_COLUMNS + " FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s ORDER BY created_at DESC,id LIMIT 51", (org, subject))
                rows = cur.fetchall()
                return {"jobs": [_row(r, JOB_FIELDS) for r in rows[:50]], "truncated": len(rows) > 50}

    def job_detail(self, org, subject, job_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + JOB_COLUMNS + " FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s AND id=%s", (org, subject, _uuid(job_id)))
                row = cur.fetchone()
                if row is None:
                    _bad("EVIDENCE_JOB_NOT_FOUND", 404)
                return {"job": _row(row, JOB_FIELDS)}

    def cancel_job(self, org, subject, job_id):
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                self._lock(cur, org, subject)
                cur.execute("SELECT " + JOB_COLUMNS + " FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s AND id=%s FOR UPDATE", (org, subject, _uuid(job_id)))
                row = cur.fetchone()
                if row is None:
                    _bad("EVIDENCE_JOB_NOT_FOUND", 404)
                job = _row(row, JOB_FIELDS)
                if job["status"] == "cancelled":
                    return {"job": job}
                if job["status"] != "queued":
                    _bad("EVIDENCE_CANCEL_UNAVAILABLE", 409)
                cur.execute("""UPDATE assessment_context.jobs SET status='cancelled',stage='cancelled',finished_at=now(),updated_at=now()
                    WHERE organization_id=%s AND owner_subject=%s AND id=%s RETURNING """ + JOB_COLUMNS, (org, subject, str(job_id)))
                job = _row(cur.fetchone(), JOB_FIELDS)
                self.audit(cur, org, subject, "assessment_context.review.cancelled", job["id"])
                return {"job": job}

    def expire_jobs(self, org, subject):
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE assessment_context.jobs SET status='failed',stage='failed',error_code='EVIDENCE_JOB_INTERRUPTED',
                    lease_until=NULL,finished_at=now(),updated_at=now() WHERE organization_id=%s AND owner_subject=%s AND status='running' AND lease_until<=now() RETURNING id::text""", (org, subject))
                expired = cur.fetchall()
                cur.execute("""UPDATE assessment_context.jobs SET status='failed',stage='failed',error_code='EVIDENCE_MODEL_WAIT_EXPIRED',
                    finished_at=now(),updated_at=now() WHERE organization_id=%s AND owner_subject=%s AND status='queued'
                    AND stage='waiting_for_model' AND created_at<=now()-interval '600 seconds' RETURNING id::text""", (org, subject))
                expired += cur.fetchall()
                for row in expired:
                    self.audit(cur, org, subject, "assessment_context.review.expired", row[0])
                return len(expired)

    def claim_job(self, org, subject):
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                self._lock(cur, org, subject)
                cur.execute("SELECT count(*) FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s AND status='running'", (org, subject))
                if cur.fetchone()[0]:
                    return None
                cur.execute("""SELECT id::text FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s
                    AND status='queued' AND next_attempt_at<=now() AND (stage<>'waiting_for_model' OR created_at>now()-interval '600 seconds')
                    ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED""", (org, subject))
                row = cur.fetchone()
                if row is None:
                    return None
                token = str(uuid.uuid4())
                cur.execute("""UPDATE assessment_context.jobs SET status='running',stage='reviewing',worker_token=%s,lease_until=now()+interval '900 seconds',
                    attempts=attempts+1,started_at=COALESCE(started_at,now()),updated_at=now() WHERE organization_id=%s AND owner_subject=%s AND id=%s RETURNING """ + JOB_COLUMNS, (token, org, subject, row[0]))
                job = _row(cur.fetchone(), JOB_FIELDS)
                _, manifest = self._context(cur, org, subject, job["context_id"])
                job["worker_token"], job["manifest"] = token, manifest
                self.audit(cur, org, subject, "assessment_context.review.started", job["id"])
                return job

    def progress(self, org, subject, job, stage):
        if stage not in {"saving", "reviewing"}:
            _bad()
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE assessment_context.jobs SET stage=%s,updated_at=now() WHERE organization_id=%s AND owner_subject=%s
                    AND id=%s AND worker_token=%s AND status='running' AND lease_until>now() RETURNING id""", (stage, org, subject, job["id"], job["worker_token"]))
                if cur.fetchone() is None:
                    _bad("EVIDENCE_JOB_LEASE_LOST", 409)

    def retry_busy(self, org, subject, job):
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE assessment_context.jobs SET
                    status=CASE WHEN created_at<=now()-interval '600 seconds' THEN 'failed' ELSE 'queued' END,
                    stage=CASE WHEN created_at<=now()-interval '600 seconds' THEN 'failed' ELSE 'waiting_for_model' END,
                    error_code=CASE WHEN created_at<=now()-interval '600 seconds' THEN 'EVIDENCE_MODEL_WAIT_EXPIRED' ELSE NULL END,
                    finished_at=CASE WHEN created_at<=now()-interval '600 seconds' THEN now() ELSE NULL END,
                    worker_token=NULL,lease_until=NULL,next_attempt_at=now()+interval '15 seconds',updated_at=now()
                    WHERE organization_id=%s AND owner_subject=%s AND id=%s AND worker_token=%s AND status='running' AND lease_until>now() RETURNING status""",
                    (org, subject, job["id"], job["worker_token"]))
                row = cur.fetchone()
                if row is None:
                    _bad("EVIDENCE_JOB_LEASE_LOST", 409)
                event = "assessment_context.review.waiting" if row[0] == "queued" else "assessment_context.review.expired"
                self.audit(cur, org, subject, event, job["id"])
                return row[0]

    def fail_job(self, org, subject, job, code):
        if not isinstance(code, str) or re.fullmatch(r"EVIDENCE_[A-Z0-9_]+", code) is None:
            code = "EVIDENCE_REVIEW_FAILED"
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE assessment_context.jobs SET status='failed',stage='failed',error_code=%s,lease_until=NULL,
                    finished_at=now(),updated_at=now() WHERE organization_id=%s AND owner_subject=%s AND id=%s AND worker_token=%s
                    AND status='running' RETURNING id""", (code, org, subject, job["id"], job["worker_token"]))
                if cur.fetchone() is None:
                    _bad("EVIDENCE_JOB_LEASE_LOST", 409)
                self.audit(cur, org, subject, "assessment_context.review.failed", job["id"])

    def complete_job(self, org, subject, job, result):
        from .evidence_qwen import validate_review
        if not isinstance(result, dict) or set(result) != {"response", "model", "input_json", "input_sha256", "profile_version", "review_state"}:
            _bad("EVIDENCE_REVIEW_INVALID")
        if result["model"] != "Qwen3-32B" or result["review_state"] != "unreviewed":
            _bad("EVIDENCE_REVIEW_INVALID")
        _text(result["profile_version"], 100)
        raw = result["input_json"]
        try:
            encoded = raw.encode("utf-8") if isinstance(raw, str) else b""
        except UnicodeError:
            _bad("EVIDENCE_REVIEW_INVALID")
        if not encoded or len(encoded) > 16000 or hashlib.sha256(encoded).hexdigest() != result["input_sha256"]:
            _bad("EVIDENCE_REVIEW_INVALID")
        with self.connection(org, subject, True) as conn:
            with conn.cursor() as cur:
                self._lock(cur, org, subject)
                cur.execute("""SELECT context_id::text FROM assessment_context.jobs WHERE organization_id=%s AND owner_subject=%s AND id=%s
                    AND worker_token=%s AND status='running' AND lease_until>now() FOR UPDATE""", (org, subject, job["id"], job["worker_token"]))
                row = cur.fetchone()
                if row is None or row[0] != job["context_id"]:
                    _bad("EVIDENCE_JOB_LEASE_LOST", 409)
                _, manifest = self._context(cur, org, subject, row[0])
                value = _decode(raw)
                if not isinstance(value, dict) or not isinstance(value.get("generation_profile"), dict) or {k: v for k, v in value.items() if k != "generation_profile"} != manifest:
                    _bad("EVIDENCE_REVIEW_INVALID")
                if value["generation_profile"].get("version") != result["profile_version"] or value["generation_profile"].get("model") != result["model"]:
                    _bad("EVIDENCE_REVIEW_INVALID")
                validate_review(result["response"], [r["id"] for r in manifest["references"]])
                cur.execute("""INSERT INTO assessment_context.reviews(organization_id,owner_subject,context_id,job_id,response_json,model,input_json,
                    input_sha256,profile_version) VALUES(%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s) RETURNING id::text""",
                    (org, subject, row[0], job["id"], json.dumps(result["response"], ensure_ascii=False), result["model"], raw, result["input_sha256"], result["profile_version"]))
                review_id = cur.fetchone()[0]
                cur.execute("""UPDATE assessment_context.jobs SET status='succeeded',stage='complete',review_id=%s,lease_until=NULL,
                    finished_at=now(),updated_at=now() WHERE organization_id=%s AND owner_subject=%s AND id=%s AND worker_token=%s
                    AND status='running' AND lease_until>now() RETURNING id""", (review_id, org, subject, job["id"], job["worker_token"]))
                if cur.fetchone() is None:
                    _bad("EVIDENCE_JOB_LEASE_LOST", 409)
                self.audit(cur, org, subject, "assessment_context.review.saved", review_id)
                return review_id


def install_assessment_context(app):
    from app import scoped_connection, tenant_context, require_portal_role, portal_audit
    from .evidence_worker import EvidenceRunner
    from .burp_xml import PARSER_VERSION
    repository = EvidenceRepository(scoped_connection, require_portal_role, portal_audit,
                                    getattr(app.state, "source_intake_repository", None))
    app.state.assessment_context_repository = repository
    runner = EvidenceRunner(repository, os.getenv("LOCAL_ORG_ID", ""), os.getenv("LOCAL_USERNAME", ""))
    app.state.assessment_context_runner = runner

    @app.on_event("startup")
    def start_runner():
        if os.getenv("KALIL_EVIDENCE_RUNNER", "true").lower() == "true":
            runner.start()

    @app.on_event("shutdown")
    def stop_runner():
        runner.stop()

    @app.middleware("http")
    async def private_headers(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/assessment-context/"):
            response.headers.update(PRIVATE)
        return response

    @app.get("/api/assessment-context/capabilities")
    def capabilities(ctx=Depends(tenant_context)):
        repository.authorize(*ctx)
        configured = False
        try:
            import ai_reasoner
            configured = ai_reasoner._settings() == "http://qwen3-inference.kalisec-ai.svc.cluster.local:8080" and os.getenv("KALIL_QWEN_MODEL", "Qwen3-32B") == "Qwen3-32B"
        except Exception:
            pass
        return private_json({"capabilities": [
            {"id": "burp_saved_items", "name": "Burp saved-items XML import", "version": PARSER_VERSION, "state": "available", "detail": "Bounded local parsing of existing captures; no traffic is sent."},
            {"id": "context_manifest", "name": "Assessment context record", "version": SCHEMA_VERSION, "state": "available", "detail": "Explicit role, workflow, source and evidence associations."},
            {"id": "source_context", "name": "Captured source selection", "version": "stage18", "state": "available" if repository.source_repository else "unavailable", "detail": "Select source captured by Stage18; static evidence only."},
            {"id": "qwen_review", "name": "Private Qwen evidence review", "version": "Qwen3-32B", "state": "configured" if configured else "disabled", "detail": "Readiness is checked when a queued review runs; analysis is an unreviewed draft."}
        ], "checked_at": datetime.now(timezone.utc).isoformat()})

    @app.get("/api/assessment-context/operations")
    def operations(application_id: uuid.UUID, ctx=Depends(tenant_context)):
        return private_json(repository.list_operations(*ctx, application_id))

    @app.get("/api/assessment-context/scenarios")
    def scenarios(operation_id: uuid.UUID, ctx=Depends(tenant_context)):
        return private_json(repository.list_scenarios(*ctx, operation_id))

    @app.get("/api/assessment-context/imports")
    def imports(application_id: uuid.UUID, ctx=Depends(tenant_context)):
        return private_json(repository.list_imports(*ctx, application_id))

    @app.post("/api/assessment-context/imports")
    async def ingest(request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx, True)
        payload = await read_json_request(request, MAX_UPLOAD)
        result = await run_in_threadpool(repository.ingest, *ctx, payload)
        return private_json(result, 200 if result["duplicate"] else 201)

    @app.get("/api/assessment-context/imports/{artifact_id}")
    def import_detail(artifact_id: uuid.UUID, ctx=Depends(tenant_context)):
        return private_json(repository.import_detail(*ctx, artifact_id))

    @app.get("/api/assessment-context/imports/{artifact_id}/original")
    def original(artifact_id: uuid.UUID, ctx=Depends(tenant_context)):
        return Response(repository.original(*ctx, artifact_id), media_type="application/octet-stream", headers={**PRIVATE,
            "Content-Disposition": 'attachment; filename="evidence-' + str(artifact_id) + '.xml"'})

    @app.get("/api/assessment-context/contexts")
    def contexts(application_id: uuid.UUID, ctx=Depends(tenant_context)):
        return private_json(repository.list_contexts(*ctx, application_id))

    @app.post("/api/assessment-context/contexts")
    async def create_context(request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx, True)
        payload = await read_json_request(request, 16384)
        result = await run_in_threadpool(repository.create_context, *ctx, payload)
        return private_json(result, 200 if result["duplicate"] else 201)

    @app.get("/api/assessment-context/contexts/{context_id}")
    def context_detail(context_id: uuid.UUID, ctx=Depends(tenant_context)):
        return private_json(repository.context_detail(*ctx, context_id))

    @app.post("/api/assessment-context/contexts/{context_id}/reviews")
    async def enqueue(context_id: uuid.UUID, request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx, True)
        payload = await read_json_request(request, 1024)
        return private_json(await run_in_threadpool(repository.enqueue_review, *ctx, context_id, payload), 202)

    @app.get("/api/assessment-context/contexts/{context_id}/export")
    def export(context_id: uuid.UUID, ctx=Depends(tenant_context)):
        return Response(repository.export(*ctx, context_id), media_type="text/markdown; charset=utf-8", headers={**PRIVATE,
            "Content-Disposition": 'attachment; filename="context-' + str(context_id) + '.md"'})

    @app.get("/api/assessment-context/jobs")
    def jobs(ctx=Depends(tenant_context)):
        return private_json(repository.list_jobs(*ctx))

    @app.get("/api/assessment-context/jobs/{job_id}")
    def job_detail(job_id: uuid.UUID, ctx=Depends(tenant_context)):
        return private_json(repository.job_detail(*ctx, job_id))

    @app.post("/api/assessment-context/jobs/{job_id}/cancel")
    async def cancel(job_id: uuid.UUID, request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx, True)
        _exact(await read_json_request(request, 1024), set())
        return private_json(await run_in_threadpool(repository.cancel_job, *ctx, job_id))

    return repository
