"""Freeze reviewed PDF excerpts into existing private assessment contexts.

No embedding model, fine-tuning, document execution or target request is used.
The caller selects exact page ranges. Existing durable evidence jobs handle Qwen.
"""
from datetime import datetime
import hashlib
import re
import uuid

from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

MAX_PAGES = 2
MAX_EXCERPT_CHARS = 2000
MAX_EXCERPT_BYTES = 6000
MAX_QUESTION = 700
FIELDS = {"reference_id", "document_id", "title", "source_group", "document_sha256",
          "page_number", "page_sha256", "start_char", "end_char", "excerpt_sha256",
          "text", "reviewed_at"}


def fail(code="EVIDENCE_DOCUMENT_SELECTION_INVALID", status=422):
    raise HTTPException(status, code)


def identifier(value):
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError()
    except (ValueError, AttributeError):
        fail()
    return value


def text(value, maximum, *, multiline=False):
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or any(ord(ch) < 32 and (not multiline or ch not in "\n\t\r") for ch in value)
            or "\x7f" in value):
        fail()
    try:
        value.encode("utf-8")
    except UnicodeError:
        fail()
    return value


def validate_selection(value):
    if not isinstance(value, dict) or set(value) != {"source_group", "pages"}:
        fail()
    group = text(value["source_group"], 120)
    if group != group.strip():
        fail()
    pages = value["pages"]
    if not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PAGES:
        fail()
    selected, seen = [], set()
    for page in pages:
        if not isinstance(page, dict) or set(page) != {"document_id", "page_number", "start_char", "end_char"}:
            fail()
        doc = identifier(page["document_id"])
        number, start, end = (page[k] for k in ("page_number", "start_char", "end_char"))
        if (type(number) is not int or not 1 <= number <= 100
                or type(start) is not int or type(end) is not int
                or not 0 <= start < end <= 100000 or end - start > MAX_EXCERPT_CHARS):
            fail()
        identity = (doc, number, start, end)
        if identity in seen:
            fail()
        seen.add(identity)
        selected.append(dict(page))
    return {"source_group": group, "pages": selected}


def reference_id(doc, number, start, end, digest):
    return f"document:{doc}:p{number}:{start}-{end}:{digest[:16]}"


def load_excerpts(cur, org, subject, selection):
    """Read only reviewed pages belonging to the caller and selected group."""
    selection = validate_selection(selection)
    cur.execute("SELECT set_config('kalisec.library_subject',%s,true)", (subject,))
    result, total = [], 0
    for item in selection["pages"]:
        cur.execute("""SELECT d.id::text,d.title,d.source_group,d.content_sha256,d.reviewed_at,
                p.page_text,p.extraction_status
            FROM knowledge.private_report_documents d
            JOIN knowledge.private_report_pages p ON p.document_id=d.id
                AND p.organization_id=d.organization_id AND p.owner_subject=d.owner_subject
            WHERE d.organization_id=%s AND d.owner_subject=%s AND d.id=%s
                AND p.organization_id=%s AND p.owner_subject=%s AND p.page_number=%s
                AND d.source_group=%s AND d.review_state='reviewed'
            FOR SHARE OF d""", (org, subject, item["document_id"], org, subject,
                                  item["page_number"], selection["source_group"]))
        row = cur.fetchone()
        if row is None:
            fail("EVIDENCE_DOCUMENT_NOT_REVIEWED", 404)
        doc, title, group, doc_hash, reviewed, full, status = row
        if status != "text_extracted" or reviewed is None or not isinstance(full, str):
            fail("EVIDENCE_DOCUMENT_TEXT_UNAVAILABLE", 422)
        start, end = item["start_char"], item["end_char"]
        if end > len(full):
            fail("EVIDENCE_DOCUMENT_RANGE_INVALID", 422)
        excerpt = full[start:end]
        if not excerpt.strip():
            fail("EVIDENCE_DOCUMENT_TEXT_UNAVAILABLE", 422)
        raw = excerpt.encode("utf-8")
        total += len(raw)
        if total > MAX_EXCERPT_BYTES:
            fail("EVIDENCE_DOCUMENT_CONTEXT_LIMIT", 413)
        digest = hashlib.sha256(raw).hexdigest()
        result.append({"reference_id": reference_id(doc, item["page_number"], start, end, digest),
                       "document_id": doc, "title": title, "source_group": group,
                       "document_sha256": doc_hash, "page_number": item["page_number"],
                       "page_sha256": hashlib.sha256(full.encode("utf-8")).hexdigest(),
                       "start_char": start, "end_char": end, "excerpt_sha256": digest,
                       "text": excerpt, "reviewed_at": reviewed.isoformat() if isinstance(reviewed, datetime) else str(reviewed)})
    validate_frozen(result)
    return result


def validate_frozen(items):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_PAGES:
        fail("EVIDENCE_MODEL_CONTEXT_INVALID")
    refs, groups, total = set(), set(), 0
    for item in items:
        if not isinstance(item, dict) or set(item) != FIELDS:
            fail("EVIDENCE_MODEL_CONTEXT_INVALID")
        validate_selection({"source_group": item["source_group"], "pages": [
            {k: item[k] for k in ("document_id", "page_number", "start_char", "end_char")}]})
        text(item["title"], 250)
        text(item["reviewed_at"], 80)
        text(item["text"], MAX_EXCERPT_CHARS, multiline=True)
        if len(item["text"]) != item["end_char"] - item["start_char"]:
            fail("EVIDENCE_MODEL_CONTEXT_INVALID")
        for field in ("document_sha256", "page_sha256", "excerpt_sha256"):
            if not isinstance(item[field], str) or re.fullmatch(r"[0-9a-f]{64}", item[field]) is None:
                fail("EVIDENCE_MODEL_CONTEXT_INVALID")
        raw = item["text"].encode("utf-8")
        if hashlib.sha256(raw).hexdigest() != item["excerpt_sha256"]:
            fail("EVIDENCE_MODEL_CONTEXT_INVALID")
        expected = reference_id(item["document_id"], item["page_number"], item["start_char"], item["end_char"], item["excerpt_sha256"])
        if item["reference_id"] != expected or expected in refs:
            fail("EVIDENCE_MODEL_CONTEXT_INVALID")
        refs.add(expected); groups.add(item["source_group"]); total += len(raw)
    if len(groups) != 1 or total > MAX_EXCERPT_BYTES:
        fail("EVIDENCE_DOCUMENT_CONTEXT_LIMIT", 413)
    return refs


def extend_manifest(manifest, excerpts, question):
    from code_explorer import canonical_bytes
    validate_frozen(excerpts)
    question = text(question, MAX_QUESTION, multiline=True)
    manifest["document_evidence"] = excerpts
    manifest["declared_context"]["reference_question"] = question
    manifest["coverage"]["document_passages_selected"] = len(excerpts)
    manifest["coverage"]["document_characters_supplied"] = sum(len(item["text"]) for item in excerpts)
    manifest["limitations"].append("Selected PDF passages are historical reference material, not evidence that the current application has the same behavior or finding. Only the selected page ranges were supplied.")
    manifest["limitations"].append("Document review state and text were frozen when this context was saved. Later library reviews do not rewrite this historical context.")
    manifest["references"] += [{"id": item["reference_id"], "kind": "document",
                                "label": item["title"] + " — PDF page " + str(item["page_number"])} for item in excerpts]
    if len(canonical_bytes(manifest)) > 12000:
        fail("EVIDENCE_DOCUMENT_CONTEXT_LIMIT", 413)
    return manifest


def request_payload(value):
    if not isinstance(value, dict) or set(value) != {"operation_id", "title", "question", "source_group", "pages", "idempotency_key"}:
        fail()
    selection = validate_selection({"source_group": value["source_group"], "pages": value["pages"]})
    return {"operation_id": identifier(value["operation_id"]), "title": text(value["title"], 200),
            "reference_question": text(value["question"], MAX_QUESTION, multiline=True),
            "document_selection": selection, "role_label": "", "workflow_step": "",
            "expected_behavior": "", "policy_reference": "", "scenario_id": None,
            "evidence_ids": [], "source_selection": None, "idempotency_key": identifier(value["idempotency_key"])}


def install_report_context(app):
    from app import tenant_context
    from code_explorer import private_json, read_json_request
    repository = getattr(app.state, "assessment_context_repository", None)
    required = {"/api/report-library/documents", "/api/report-library/search"}
    available = repository is not None and required.issubset({getattr(r, "path", "") for r in app.routes})
    if not available:
        raise RuntimeError("Report Knowledge requires the private PDF and assessment evidence modules")

    @app.get("/api/report-knowledge/capabilities")
    def report_knowledge_capabilities(ctx=Depends(tenant_context)):
        repository.authorize(*ctx)
        return private_json({"schema_version": "kalisec.report-context.v1", "available": True,
                             "model": "Qwen3-32B", "retrieval": "reviewed_selected_passages",
                             "training": False, "requires_review": True,
                             "limits": {"pages": MAX_PAGES, "excerpt_chars": MAX_EXCERPT_CHARS,
                                        "excerpt_bytes": MAX_EXCERPT_BYTES, "question_chars": MAX_QUESTION}})

    @app.post("/api/report-knowledge/contexts")
    async def create_report_context(request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx, True)
        value = await read_json_request(request, 8192)
        payload = request_payload(value)
        result = await run_in_threadpool(repository.create_context, *ctx, payload)
        return private_json(result, 200 if result["duplicate"] else 201)
