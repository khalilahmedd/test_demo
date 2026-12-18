"""Private, owner-scoped PDF library. No model calls or target execution.

Original reports remain immutable. Extracted text is searchable only after the
owner reviews the document, and only inside an explicitly selected source group.
"""
import asyncio
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date
from typing import Literal
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, StrictStr, ValidationError
from starlette.concurrency import run_in_threadpool

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_METADATA_HEADER = 4096
MAX_WORKER_BYTES = 16 * 1024 * 1024
MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_PAGE_CHARS = 100_000
MAX_PAGES = 100
WORKER_TIMEOUT = 60
UPLOAD_TIMEOUT = 60
MAX_JSON_BYTES = 20 * 1024
JSON_TIMEOUT = 30
PDF_SLOT = threading.BoundedSemaphore(1)
WORKER_PATH = Path(__file__).with_name("pdf_worker.py")
LIMITATIONS = {
    "TEXT_EXTRACTION_ONLY", "NO_OCR_OR_IMAGE_CONTENT_ANALYSIS",
    "READING_ORDER_NOT_VERIFIED", "FORM_FIELDS_AND_ANNOTATIONS_NOT_EXTRACTED",
}
WORKER_ERRORS = {
    "PDF_INPUT_TOO_LARGE", "PDF_INVALID_SIGNATURE", "PDF_MALFORMED",
    "PDF_ENCRYPTED", "PDF_PAGE_LIMIT", "PDF_PAGE_TEXT_LIMIT",
    "PDF_TOTAL_TEXT_LIMIT", "PDF_CONTENT_LIMIT", "PDF_RESOURCE_LIMIT",
    "PDF_CPU_LIMIT", "PDF_UNSUPPORTED_FEATURE", "PDF_EXTRACTION_WARNING",
    "PDF_UNSAFE_OPERATION", "PDF_DEPENDENCY_UNAVAILABLE",
    "PDF_LIMIT_SETUP_FAILED", "PDF_INTERNAL_ERROR",
}
DOCUMENT_COLUMNS = """id::text, filename, title, source_group, report_date,
    content_sha256, size_bytes, page_count, extracted_chars,
    extractable_page_count, review_state, created_at, reviewed_at, review_notes"""


class ReviewInput(BaseModel):
    decision: Literal["reviewed", "rejected"]
    notes: StrictStr = Field(default="", max_length=4000)

    class Config:
        extra = "forbid"


class SearchInput(BaseModel):
    q: StrictStr = Field(min_length=1, max_length=200)
    source_group: StrictStr = Field(min_length=1, max_length=120)

    class Config:
        extra = "forbid"


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_key")
        value[key] = item
    return value


def _reject_constant(_value):
    raise ValueError("nonfinite_number")


def _strict_json(value):
    return json.loads(value, object_pairs_hook=_unique_object,
                      parse_constant=_reject_constant)


def _label(value, maximum, code="REPORT_METADATA_INVALID"):
    if not isinstance(value, str):
        raise HTTPException(400, code)
    value = value.strip()
    if not value or len(value) > maximum or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise HTTPException(400, code)
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise HTTPException(400, code) from None
    return value


def _decode_metadata(header):
    if not isinstance(header, str) or not header or len(header) > MAX_METADATA_HEADER:
        raise HTTPException(400, "REPORT_METADATA_INVALID")
    try:
        raw = base64.b64decode(header, validate=True)
        data = _strict_json(raw.decode("utf-8"))
    except (ValueError, UnicodeError, binascii.Error, RecursionError):
        raise HTTPException(400, "REPORT_METADATA_INVALID") from None
    required = {"filename", "title", "source_group"}
    if not isinstance(data, dict) or not required.issubset(data) or set(data) - required - {"report_date"}:
        raise HTTPException(400, "REPORT_METADATA_INVALID")
    filename = _label(data["filename"], 180)
    if "/" in filename or "\\" in filename or not filename.lower().endswith(".pdf"):
        raise HTTPException(400, "REPORT_METADATA_INVALID")
    title = _label(data["title"], 250)
    source_group = _label(data["source_group"], 120)
    value = data.get("report_date")
    report_date = None
    if value not in (None, ""):
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise HTTPException(400, "REPORT_METADATA_INVALID")
        try:
            report_date = date.fromisoformat(value)
        except ValueError:
            raise HTTPException(400, "REPORT_METADATA_INVALID") from None
    return {"filename": filename, "title": title, "source_group": source_group,
            "report_date": report_date}


async def _read_private_input(request, model, invalid_code):
    """Bound private JSON and avoid framework errors echoing submitted text."""
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "REPORT_CONTENT_TYPE_REQUIRED")
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            count = int(declared)
        except ValueError:
            raise HTTPException(422, "REPORT_REQUEST_INVALID") from None
        if count < 0:
            raise HTTPException(422, "REPORT_REQUEST_INVALID")
        if count > MAX_JSON_BYTES:
            raise HTTPException(413, "REPORT_INPUT_TOO_LARGE")

    async def consume():
        content = bytearray()
        async for part in request.stream():
            if len(content) + len(part) > MAX_JSON_BYTES:
                raise HTTPException(413, "REPORT_INPUT_TOO_LARGE")
            content.extend(part)
        try:
            value = _strict_json(content.decode("utf-8"))
            if not isinstance(value, dict):
                raise ValueError("shape")
            parsed = model(**value)
            for item in value.values():
                if isinstance(item, str):
                    item.encode("utf-8")
                    if "\x00" in item:
                        raise ValueError("text")
            return parsed
        except (ValidationError, ValueError, TypeError, UnicodeError, RecursionError):
            raise HTTPException(422, invalid_code) from None

    try:
        return await asyncio.wait_for(consume(), timeout=JSON_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(408, "REPORT_REQUEST_TIMEOUT") from None


async def _read_pdf(request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/pdf":
        raise HTTPException(415, "PDF_CONTENT_TYPE_REQUIRED")
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            count = int(declared)
        except ValueError:
            raise HTTPException(400, "PDF_CONTENT_LENGTH_INVALID") from None
        if count < 0:
            raise HTTPException(400, "PDF_CONTENT_LENGTH_INVALID")
        if count > MAX_PDF_BYTES:
            raise HTTPException(413, "PDF_INPUT_TOO_LARGE")
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_PDF_BYTES:
            raise HTTPException(413, "PDF_INPUT_TOO_LARGE")
        payload.extend(chunk)
    if not payload.startswith(b"%PDF-"):
        raise HTTPException(422, "PDF_INVALID_SIGNATURE")
    return bytes(payload)


def _terminate_worker(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _run_pdf_worker(payload, worker_path=WORKER_PATH):
    """Bound input, output and elapsed time without retaining child stderr.

    The worker inherits no database credentials or other Core environment values.
    Its stdout is read incrementally, so a faulty child cannot fill parent memory.
    """
    if len(payload) > MAX_PDF_BYTES:
        raise HTTPException(413, "PDF_INPUT_TOO_LARGE")
    process = None
    try:
        process = subprocess.Popen(
            [sys.executable, "-I", str(worker_path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0, close_fds=True, start_new_session=True,
            env={"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
        )
        deadline = time.monotonic() + WORKER_TIMEOUT
        output = bytearray()
        sent = 0
        view = memoryview(payload)
        os.set_blocking(process.stdin.fileno(), False)
        os.set_blocking(process.stdout.fileno(), False)
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdin, selectors.EVENT_WRITE, "input")
            selector.register(process.stdout, selectors.EVENT_READ, "output")
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise HTTPException(504, "PDF_WORKER_TIMEOUT")
                for key, _events in selector.select(min(remaining, 1.0)):
                    if key.data == "input":
                        try:
                            written = os.write(key.fd, view[sent:sent + 65536])
                            sent += written
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            sent = len(payload)
                        if sent >= len(payload):
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                    else:
                        try:
                            chunk = os.read(key.fd, 65536)
                        except BlockingIOError:
                            continue
                        if not chunk:
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                        else:
                            if len(output) + len(chunk) > MAX_WORKER_BYTES:
                                raise HTTPException(502, "PDF_WORKER_OUTPUT_LIMIT")
                            output.extend(chunk)
        try:
            return_code = process.wait(timeout=max(0.001, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "PDF_WORKER_TIMEOUT") from None
        if return_code < 0:
            code = "PDF_CPU_LIMIT" if return_code == -signal.SIGXCPU else "PDF_RESOURCE_LIMIT"
            raise HTTPException(422, code)
        try:
            result = _strict_json(output.decode("utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            raise HTTPException(502, "PDF_WORKER_PROTOCOL_INVALID") from None
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise HTTPException(502, "PDF_WORKER_PROTOCOL_INVALID")
        if result["ok"] is False:
            error = result.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            if not isinstance(code, str) or code not in WORKER_ERRORS:
                raise HTTPException(502, "PDF_WORKER_PROTOCOL_INVALID")
            status_code = 422
            if code in {"PDF_INPUT_TOO_LARGE", "PDF_PAGE_LIMIT", "PDF_PAGE_TEXT_LIMIT", "PDF_TOTAL_TEXT_LIMIT", "PDF_CONTENT_LIMIT"}:
                status_code = 413
            elif code in {"PDF_DEPENDENCY_UNAVAILABLE", "PDF_LIMIT_SETUP_FAILED", "PDF_INTERNAL_ERROR"}:
                status_code = 503
            raise HTTPException(status_code, code)
        if return_code != 0:
            raise HTTPException(502, "PDF_WORKER_PROTOCOL_INVALID")
        return _validate_extraction(result)
    except HTTPException:
        raise
    except (OSError, ValueError):
        raise HTTPException(503, "PDF_WORKER_UNAVAILABLE") from None
    finally:
        if process is not None:
            _terminate_worker(process)
            for pipe in (process.stdin, process.stdout):
                if pipe is not None:
                    pipe.close()


def _validate_extraction(result):
    def invalid():
        raise HTTPException(502, "PDF_WORKER_PROTOCOL_INVALID")

    if not isinstance(result, dict) or set(result) != {"ok", "version", "page_count", "pages", "gaps", "limitations"}:
        invalid()
    if result["ok"] is not True or type(result["version"]) is not int or result["version"] != 1:
        invalid()
    count = result["page_count"]
    pages = result["pages"]
    if type(count) is not int or not 1 <= count <= MAX_PAGES or not isinstance(pages, list) or len(pages) != count:
        invalid()
    total_bytes = 0
    total_chars = 0
    extractable_count = 0
    expected_gaps = []
    for number, page in enumerate(pages, 1):
        if not isinstance(page, dict) or set(page) != {"page_number", "text", "extracted_chars", "status"}:
            invalid()
        text = page["text"]
        if type(page["page_number"]) is not int or page["page_number"] != number or not isinstance(text, str):
            invalid()
        if len(text) > MAX_PAGE_CHARS or type(page["extracted_chars"]) is not int or page["extracted_chars"] != len(text):
            invalid()
        try:
            total_bytes += len(text.encode("utf-8"))
        except UnicodeError:
            raise HTTPException(422, "PDF_UNSUPPORTED_FEATURE") from None
        if "\x00" in text:
            raise HTTPException(422, "PDF_UNSUPPORTED_FEATURE")
        total_chars += len(text)
        if total_bytes > MAX_TEXT_BYTES or total_chars > MAX_TEXT_BYTES:
            invalid()
        expected_status = "text_extracted" if text.strip() else "no_extractable_text"
        if page["status"] != expected_status:
            invalid()
        if text.strip():
            extractable_count += 1
        else:
            expected_gaps.append({"page_number": number, "code": "NO_EXTRACTABLE_TEXT"})
    if result["gaps"] != expected_gaps:
        invalid()
    limitations = result["limitations"]
    if not isinstance(limitations, list) or any(not isinstance(item, str) for item in limitations):
        invalid()
    if len(limitations) != len(LIMITATIONS) or set(limitations) != LIMITATIONS:
        invalid()
    return {**result, "extracted_chars": total_chars, "extractable_page_count": extractable_count}


def _document(row):
    names = ("id", "filename", "title", "source_group", "report_date", "sha256",
             "size_bytes", "page_count", "extracted_chars", "extractable_page_count",
             "review_state", "created_at", "reviewed_at", "review_notes")
    result = dict(zip(names, row))
    for name in ("report_date", "created_at", "reviewed_at"):
        if result.get(name) is not None:
            result[name] = result[name].isoformat()
    return result


def _excerpt(text, query):
    words = re.findall(r"\w+", query.lower())
    lowered = text.lower()
    positions = [lowered.find(word) for word in words if word]
    positions = [position for position in positions if position >= 0]
    start = max(0, min(positions) - 100) if positions else 0
    return " ".join(text[start:start + 700].split())


class ReportRepository:
    def __init__(self, scoped_connection, require_role, audit):
        self.scoped_connection = scoped_connection
        self.require_role = require_role
        self.audit = audit

    @contextmanager
    def connection(self, org, subject, write=False):
        try:
            with self.scoped_connection(org) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('kalisec.library_subject', %s, true)", (subject,))
                self.require_role(conn, org, subject, write=write)
                yield conn
        except HTTPException:
            raise
        except Exception:
            # Database errors can include parameter values. Return a fixed code
            # instead of logging exception details that might contain report data.
            raise HTTPException(503, "REPORT_LIBRARY_STORAGE_ERROR") from None

    def authorize(self, org, subject, write=False):
        with self.connection(org, subject, write=write):
            pass

    def list_documents(self, org, subject):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + DOCUMENT_COLUMNS + """
                    FROM knowledge.private_report_documents
                    WHERE organization_id=%s AND owner_subject=%s
                    ORDER BY created_at DESC, id LIMIT 201""", (org, subject))
                rows = cur.fetchall()
                return {"documents": [_document(row) for row in rows[:200]],
                        "truncated": len(rows) > 200}

    def duplicate(self, org, subject, source_group, digest):
        with self.connection(org, subject, write=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + DOCUMENT_COLUMNS + """
                    FROM knowledge.private_report_documents
                    WHERE organization_id=%s AND owner_subject=%s
                      AND source_group=%s AND content_sha256=%s""",
                    (org, subject, source_group, digest))
                row = cur.fetchone()
                return _document(row) if row else None

    def ingest(self, org, subject, metadata, payload, worker=_run_pdf_worker):
        digest = hashlib.sha256(payload).hexdigest()
        existing = self.duplicate(org, subject, metadata["source_group"], digest)
        if existing:
            return {"document": existing, "duplicate": True}
        extraction = worker(payload)
        # Validate again for injected workers in offline tests and future adapters.
        wire = {key: extraction[key] for key in ("ok", "version", "page_count", "pages", "gaps", "limitations")}
        extraction = _validate_extraction(wire)
        review_state = "pending_review" if extraction["extractable_page_count"] else "needs_ocr"
        with self.connection(org, subject, write=True) as conn:
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO knowledge.private_report_documents
                    (organization_id,owner_subject,filename,title,source_group,report_date,
                     content_sha256,size_bytes,original_pdf,page_count,extracted_chars,
                     extractable_page_count,processing_gaps,limitations,review_state)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s)
                    ON CONFLICT (organization_id,owner_subject,source_group,content_sha256)
                    DO NOTHING RETURNING """ + DOCUMENT_COLUMNS,
                    (org, subject, metadata["filename"], metadata["title"], metadata["source_group"],
                     metadata["report_date"], digest, len(payload), payload, extraction["page_count"],
                     extraction["extracted_chars"], extraction["extractable_page_count"],
                     json.dumps(extraction["gaps"]), json.dumps(extraction["limitations"]), review_state))
                row = cur.fetchone()
                if row is None:
                    cur.execute("SELECT " + DOCUMENT_COLUMNS + """
                        FROM knowledge.private_report_documents
                        WHERE organization_id=%s AND owner_subject=%s
                          AND source_group=%s AND content_sha256=%s""",
                        (org, subject, metadata["source_group"], digest))
                    row = cur.fetchone()
                    if row is None:
                        raise HTTPException(503, "REPORT_LIBRARY_STORAGE_ERROR")
                    return {"document": _document(row), "duplicate": True}
                document = _document(row)
                for page in extraction["pages"]:
                    cur.execute("""INSERT INTO knowledge.private_report_pages
                        (organization_id,owner_subject,document_id,page_number,page_text,
                         extracted_chars,extraction_status) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        (org, subject, document["id"], page["page_number"], page["text"],
                         page["extracted_chars"], page["status"]))
                self.audit(cur, org, subject, "report_library.document.imported", document["id"])
                return {"document": document, "duplicate": False}

    def detail(self, org, subject, document_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT " + DOCUMENT_COLUMNS + """, processing_gaps, limitations
                    FROM knowledge.private_report_documents
                    WHERE organization_id=%s AND owner_subject=%s AND id=%s""",
                    (org, subject, document_id))
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(404, "REPORT_NOT_FOUND")
                cur.execute("""SELECT page_number,extracted_chars,extraction_status
                    FROM knowledge.private_report_pages
                    WHERE organization_id=%s AND owner_subject=%s AND document_id=%s
                    ORDER BY page_number""", (org, subject, document_id))
                pages = [{"page_number": item[0], "extracted_chars": item[1], "status": item[2]}
                         for item in cur.fetchall()]
                return {"document": _document(row[:14]), "pages": pages,
                        "gaps": row[14], "limitations": row[15]}

    def page(self, org, subject, document_id, page_number):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT page_text,extracted_chars,extraction_status
                    FROM knowledge.private_report_pages
                    WHERE organization_id=%s AND owner_subject=%s
                      AND document_id=%s AND page_number=%s""",
                    (org, subject, document_id, page_number))
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(404, "REPORT_PAGE_NOT_FOUND")
                return {"document_id": str(document_id), "page_number": page_number,
                        "text": row[0], "extracted_chars": row[1], "status": row[2]}

    def file(self, org, subject, document_id):
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT original_pdf,filename
                    FROM knowledge.private_report_documents
                    WHERE organization_id=%s AND owner_subject=%s AND id=%s""",
                    (org, subject, document_id))
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(404, "REPORT_NOT_FOUND")
                self.audit(cur, org, subject, "report_library.document.downloaded", str(document_id))
                return bytes(row[0]), row[1]

    def review(self, org, subject, document_id, decision, notes):
        with self.connection(org, subject, write=True) as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT extractable_page_count
                    FROM knowledge.private_report_documents
                    WHERE organization_id=%s AND owner_subject=%s AND id=%s FOR UPDATE""",
                    (org, subject, document_id))
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(404, "REPORT_NOT_FOUND")
                if decision == "reviewed" and row[0] == 0:
                    raise HTTPException(409, "REPORT_NEEDS_OCR")
                cur.execute("""UPDATE knowledge.private_report_documents
                    SET review_state=%s,review_notes=%s,reviewed_at=now(),updated_at=now()
                    WHERE organization_id=%s AND owner_subject=%s AND id=%s
                    RETURNING """ + DOCUMENT_COLUMNS,
                    (decision, notes, org, subject, document_id))
                document = _document(cur.fetchone())
                self.audit(cur, org, subject, "report_library.document." + decision, str(document_id))
                return {"document": document}

    def search(self, org, subject, query, source_group):
        query = _label(query, 200, "REPORT_SEARCH_INVALID")
        source_group = _label(source_group, 120, "REPORT_SEARCH_INVALID")
        with self.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT d.id::text,d.title,d.source_group,p.page_number,p.page_text,
                    ts_rank_cd(to_tsvector('simple'::regconfig,p.page_text),
                               plainto_tsquery('simple'::regconfig,%s)) AS score
                    FROM knowledge.private_report_documents d
                    JOIN knowledge.private_report_pages p
                      ON p.organization_id=d.organization_id AND p.owner_subject=d.owner_subject
                         AND p.document_id=d.id
                    WHERE d.organization_id=%s AND d.owner_subject=%s
                      AND p.organization_id=%s AND p.owner_subject=%s
                      AND d.source_group=%s AND d.review_state='reviewed'
                      AND to_tsvector('simple'::regconfig,p.page_text)
                          @@ plainto_tsquery('simple'::regconfig,%s)
                    ORDER BY score DESC,d.created_at DESC,p.page_number LIMIT 51""",
                    (query, org, subject, org, subject, source_group, query))
                rows = cur.fetchall()
                results = [{"document_id": row[0], "title": row[1], "source_group": row[2],
                            "page_number": row[3], "excerpt": _excerpt(row[4], query),
                            "rank": float(row[5])} for row in rows[:50]]
                return {"results": results, "q": query, "source_group": source_group,
                        "truncated": len(rows) > 50}


def _private_json(value, status_code=200):
    return JSONResponse(jsonable_encoder(value), status_code=status_code,
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def install_report_library(app):
    from app import scoped_connection, tenant_context, require_portal_role, portal_audit
    repository = ReportRepository(scoped_connection, require_portal_role, portal_audit)

    @app.get("/api/report-library/documents")
    def list_documents(ctx=Depends(tenant_context)):
        return _private_json(repository.list_documents(*ctx))

    @app.post("/api/report-library/documents")
    async def upload_document(request: Request, ctx=Depends(tenant_context)):
        org, subject = ctx
        await run_in_threadpool(repository.authorize, org, subject, True)
        slot = PDF_SLOT
        if not slot.acquire(blocking=False):
            raise HTTPException(429, "REPORT_LIBRARY_BUSY", headers={"Retry-After": "5"})
        release_here = True
        try:
            metadata = _decode_metadata(request.headers.get("x-kalisec-pdf-metadata"))
            try:
                payload = await asyncio.wait_for(_read_pdf(request), timeout=UPLOAD_TIMEOUT)
            except asyncio.TimeoutError:
                raise HTTPException(408, "PDF_UPLOAD_TIMEOUT") from None
            work = asyncio.create_task(run_in_threadpool(repository.ingest, org, subject, metadata, payload))
            try:
                result = await asyncio.shield(work)
            except asyncio.CancelledError:
                # A disconnected caller must not make a still-running parser
                # release the process-wide capacity limit prematurely.
                release_here = False
                def release_when_finished(future):
                    try:
                        if not future.cancelled():
                            future.exception()
                    finally:
                        slot.release()
                work.add_done_callback(release_when_finished)
                raise
            return _private_json(result, 200 if result["duplicate"] else 201)
        finally:
            if release_here:
                slot.release()

    @app.get("/api/report-library/documents/{document_id}")
    def get_document(document_id: uuid.UUID, ctx=Depends(tenant_context)):
        return _private_json(repository.detail(*ctx, document_id))

    @app.get("/api/report-library/documents/{document_id}/pages/{page_number}")
    def get_page(document_id: uuid.UUID, page_number: int, ctx=Depends(tenant_context)):
        if not 1 <= page_number <= MAX_PAGES:
            raise HTTPException(404, "REPORT_PAGE_NOT_FOUND")
        return _private_json(repository.page(*ctx, document_id, page_number))

    @app.get("/api/report-library/documents/{document_id}/file")
    def get_file(document_id: uuid.UUID, ctx=Depends(tenant_context)):
        content, filename = repository.file(*ctx, document_id)
        return Response(content, media_type="application/pdf", headers={
            "Content-Disposition": "attachment; filename=\"report.pdf\"; filename*=UTF-8''" + quote(filename, safe=""),
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        })

    @app.post("/api/report-library/documents/{document_id}/review")
    async def review_document(document_id: uuid.UUID, request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx, True)
        payload = await _read_private_input(request, ReviewInput, "REPORT_REVIEW_INVALID")
        result = await run_in_threadpool(repository.review, *ctx, document_id, payload.decision, payload.notes)
        return _private_json(result)

    @app.post("/api/report-library/search")
    async def search_documents(request: Request, ctx=Depends(tenant_context)):
        await run_in_threadpool(repository.authorize, *ctx)
        payload = await _read_private_input(request, SearchInput, "REPORT_SEARCH_INVALID")
        result = await run_in_threadpool(repository.search, *ctx, payload.q, payload.source_group)
        return _private_json(result)
