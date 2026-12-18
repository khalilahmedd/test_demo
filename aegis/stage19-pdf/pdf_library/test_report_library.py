"""Offline API, repository and real-worker tests using synthetic report data only.

The SQL engine integration tests live separately in test_report_library_rls.mjs.
No real report, model request, network connection or application target is used.
"""
import asyncio
import base64
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException
import report_library as library

ORG = "00000000-0000-4000-8000-000000000001"
OWNER = "fixture-owner"
DOC = "00000000-0000-4000-8000-000000000002"
PDF = b"%PDF-synthetic-fixture"
METADATA = {"filename": "fixture.pdf", "title": "Synthetic report",
            "source_group": "Fixture bank", "report_date": None}


def header(metadata=None):
    return base64.b64encode(json.dumps(metadata or METADATA, ensure_ascii=False).encode()).decode()


def extraction(text="Synthetic report text."):
    return {"ok": True, "version": 1, "page_count": 1,
            "pages": [{"page_number": 1, "text": text, "extracted_chars": len(text),
                       "status": "text_extracted" if text.strip() else "no_extractable_text"}],
            "gaps": [] if text.strip() else [{"page_number": 1, "code": "NO_EXTRACTABLE_TEXT"}],
            "limitations": sorted(library.LIMITATIONS)}


def document_row(state="pending_review", extractable=1):
    return (DOC, "fixture.pdf", "Synthetic report", "Fixture bank", None,
            hashlib.sha256(PDF).hexdigest(), len(PDF), 1, 22, extractable, state,
            datetime(2026, 1, 1, tzinfo=timezone.utc), None, "")


class ScriptedDatabase:
    def __init__(self, commands):
        self.commands = list(commands)
        self.calls = []
        self.scopes = []
        self.roles = Mock()
        self.audit = Mock()

    @contextmanager
    def scoped(self, org):
        self.scopes.append(org)
        yield self

    def cursor(self):
        database = self
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=()):
                database.calls.append((sql, params))
                self.result = None
                if "set_config('kalisec.library_subject'" in sql:
                    return
                if not database.commands:
                    raise AssertionError("Unexpected SQL operation")
                expected, self.result = database.commands.pop(0)
                if expected not in sql:
                    raise AssertionError("Unexpected SQL sequence")
            def fetchone(self): return self.result
            def fetchall(self): return self.result or []
        return Cursor()

    def repository(self):
        return library.ReportRepository(self.scoped, self.roles, self.audit)


def make_app(repository):
    app = FastAPI()
    source = types.ModuleType("app")
    source.scoped_connection = Mock()
    source.require_portal_role = Mock()
    source.portal_audit = Mock()
    def tenant_context():
        return ORG, OWNER
    source.tenant_context = tenant_context
    with patch.dict(sys.modules, {"app": source}):
        with patch.object(library, "ReportRepository", return_value=repository):
            library.install_report_library(app)
    @app.get("/health/live")
    async def health():
        return {"status": "alive"}
    return app


async def call_app(app, method, path, body=b"", headers=None, read_counter=None):
    messages = []
    supplied = False
    headers = headers or {}
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": method, "scheme": "https", "path": path, "raw_path": path.encode(),
             "query_string": b"", "root_path": "",
             "headers": [(key.lower().encode(), value.encode()) for key, value in headers.items()],
             "client": ("fixture-client", 1), "server": ("fixture-server", 443)}
    async def receive():
        nonlocal supplied
        if read_counter is not None:
            read_counter.append(1)
        if not supplied:
            supplied = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}
    async def send(message):
        messages.append(message)
    await app(scope, receive, send)
    start = next(item for item in messages if item["type"] == "http.response.start")
    data = b"".join(item.get("body", b"") for item in messages if item["type"] == "http.response.body")
    return start["status"], data, dict(start["headers"])


class MetadataAndProtocolTests(unittest.TestCase):
    def test_unicode_metadata_is_preserved_and_date_is_typed(self):
        metadata = dict(METADATA, title="تقرير تجريبي", filename="تقرير.pdf", report_date="2026-01-01")
        parsed = library._decode_metadata(header(metadata))
        self.assertEqual(parsed["title"], metadata["title"])
        self.assertEqual(parsed["filename"], metadata["filename"])
        self.assertEqual(parsed["report_date"], date(2026, 1, 1))

    def test_metadata_rejects_bad_encoding_duplicate_fields_and_private_scope_injection(self):
        duplicate = base64.b64encode(b'{"title":"one","title":"two"}').decode()
        cases = ["%%%", "a" * 4097, duplicate,
                 header(dict(METADATA, owner_subject="other-user")),
                 header(dict(METADATA, filename="../fixture.pdf")),
                 header(dict(METADATA, filename="fixture\r\n.pdf")),
                 header(dict(METADATA, report_date="2026-99-01")),
                 header(dict(METADATA, title=False))]
        for value in cases:
            with self.subTest(length=len(value)):
                with self.assertRaises(HTTPException) as cm:
                    library._decode_metadata(value)
                self.assertEqual(cm.exception.detail, "REPORT_METADATA_INVALID")

    def test_extraction_preserves_text_and_reports_whitespace_gap(self):
        text = "  Line one\nLine two  "
        result = library._validate_extraction(extraction(text))
        self.assertEqual(result["pages"][0]["text"], text)
        self.assertEqual(result["extracted_chars"], len(text))
        self.assertEqual(result["extractable_page_count"], 1)
        result = library._validate_extraction(extraction(" \n\t"))
        self.assertEqual(result["extractable_page_count"], 0)
        self.assertGreater(result["extracted_chars"], 0)

    def test_extraction_rejects_inconsistent_page_counts_statuses_and_extra_keys(self):
        cases = []
        for key, value in [("version", True), ("page_count", 2), ("gaps", [{"page_number": 1, "code": "secret"}]),
                           ("limitations", [])]:
            item = extraction()
            item[key] = value
            cases.append(item)
        item = extraction()
        item["pages"][0]["page_number"] = 2
        cases.append(item)
        item = extraction()
        item["pages"][0]["extracted_chars"] = 1
        cases.append(item)
        item = extraction()
        item["pages"][0]["status"] = "no_extractable_text"
        cases.append(item)
        item = extraction()
        item["untrusted"] = "private-fixture-value"
        cases.append(item)
        for item in cases:
            with self.assertRaises(HTTPException) as cm:
                library._validate_extraction(item)
            self.assertEqual(cm.exception.detail, "PDF_WORKER_PROTOCOL_INVALID")

    def test_storage_incompatible_characters_fail_without_silent_rewriting(self):
        for text in ["a\x00b", "a\ud800b"]:
            with self.assertRaises(HTTPException) as cm:
                library._validate_extraction(extraction(text))
            self.assertEqual(cm.exception.detail, "PDF_UNSUPPORTED_FEATURE")


class RepositoryTests(unittest.TestCase):
    def test_list_sets_local_subject_and_filters_both_dimensions(self):
        db = ScriptedDatabase([("FROM knowledge.private_report_documents", [document_row()])])
        result = db.repository().list_documents(ORG, OWNER)
        self.assertEqual(result["documents"][0]["id"], DOC)
        self.assertEqual(db.scopes, [ORG])
        self.assertIn("true", db.calls[0][0])
        self.assertEqual(db.calls[0][1], (OWNER,))
        self.assertIn("organization_id=%s AND owner_subject=%s", db.calls[1][0])
        self.assertEqual(db.calls[1][1], (ORG, OWNER))
        db.roles.assert_called_once_with(db, ORG, OWNER, write=False)

    def test_duplicate_is_scoped_by_owner_organization_and_source_group(self):
        db = ScriptedDatabase([("FROM knowledge.private_report_documents", document_row())])
        worker = Mock()
        result = db.repository().ingest(ORG, OWNER, METADATA, PDF, worker)
        self.assertTrue(result["duplicate"])
        worker.assert_not_called()
        self.assertEqual(db.calls[1][1], (ORG, OWNER, "Fixture bank", hashlib.sha256(PDF).hexdigest()))
        self.assertFalse(any("INSERT" in sql for sql, _ in db.calls))

    def test_worker_failure_makes_no_insert_and_no_import_audit(self):
        db = ScriptedDatabase([("FROM knowledge.private_report_documents", None)])
        worker = Mock(side_effect=HTTPException(422, "PDF_MALFORMED"))
        with self.assertRaises(HTTPException) as cm:
            db.repository().ingest(ORG, OWNER, METADATA, PDF, worker)
        self.assertEqual(cm.exception.detail, "PDF_MALFORMED")
        self.assertFalse(any("INSERT" in sql for sql, _ in db.calls))
        db.audit.assert_not_called()

    def test_success_inserts_original_and_pages_in_one_owner_scoped_transaction(self):
        db = ScriptedDatabase([
            ("FROM knowledge.private_report_documents", None),
            ("INSERT INTO knowledge.private_report_documents", document_row()),
            ("INSERT INTO knowledge.private_report_pages", None),
        ])
        result = db.repository().ingest(ORG, OWNER, METADATA, PDF, Mock(return_value=extraction()))
        self.assertFalse(result["duplicate"])
        insert = next(params for sql, params in db.calls if "INSERT INTO knowledge.private_report_documents" in sql)
        self.assertEqual(insert[0:2], (ORG, OWNER))
        self.assertEqual(insert[6:9], (hashlib.sha256(PDF).hexdigest(), len(PDF), PDF))
        self.assertEqual(insert[-1], "pending_review")
        page = next(params for sql, params in db.calls if "INSERT INTO knowledge.private_report_pages" in sql)
        self.assertEqual(page[:4], (ORG, OWNER, DOC, 1))
        self.assertEqual(page[4], "Synthetic report text.")
        self.assertEqual(db.audit.call_args.args[-2:], ("report_library.document.imported", DOC))
        self.assertFalse(db.commands)

    def test_all_whitespace_is_stored_as_needs_ocr(self):
        db = ScriptedDatabase([
            ("FROM knowledge.private_report_documents", None),
            ("INSERT INTO knowledge.private_report_documents", document_row("needs_ocr", 0)),
            ("INSERT INTO knowledge.private_report_pages", None),
        ])
        result = db.repository().ingest(ORG, OWNER, METADATA, PDF, Mock(return_value=extraction(" \n")))
        insert = next(params for sql, params in db.calls if "INSERT INTO knowledge.private_report_documents" in sql)
        self.assertEqual(insert[-1], "needs_ocr")
        self.assertEqual(result["document"]["review_state"], "needs_ocr")

    def test_concurrent_duplicate_conflict_does_not_insert_second_page_set(self):
        db = ScriptedDatabase([
            ("FROM knowledge.private_report_documents", None),
            ("INSERT INTO knowledge.private_report_documents", None),
            ("FROM knowledge.private_report_documents", document_row()),
        ])
        result = db.repository().ingest(ORG, OWNER, METADATA, PDF, Mock(return_value=extraction()))
        self.assertTrue(result["duplicate"])
        self.assertFalse(any("INSERT INTO knowledge.private_report_pages" in sql for sql, _ in db.calls))
        db.audit.assert_not_called()

    def test_not_found_does_not_distinguish_other_owner_document(self):
        db = ScriptedDatabase([("FROM knowledge.private_report_documents", None)])
        with self.assertRaises(HTTPException) as cm:
            db.repository().detail(ORG, OWNER, DOC)
        self.assertEqual(cm.exception.status_code, 404)
        self.assertEqual(db.calls[1][1], (ORG, OWNER, DOC))

    def test_review_requires_extractable_pages_and_never_updates_source(self):
        db = ScriptedDatabase([("SELECT extractable_page_count", (0,))])
        with self.assertRaises(HTTPException) as cm:
            db.repository().review(ORG, OWNER, DOC, "reviewed", "")
        self.assertEqual(cm.exception.detail, "REPORT_NEEDS_OCR")
        self.assertFalse(any(sql.lstrip().startswith("UPDATE ") for sql, _ in db.calls))
        db = ScriptedDatabase([
            ("SELECT extractable_page_count", (0,)),
            ("UPDATE knowledge.private_report_documents", document_row("rejected", 0)),
        ])
        result = db.repository().review(ORG, OWNER, DOC, "rejected", "Unreadable fixture")
        self.assertEqual(result["document"]["review_state"], "rejected")
        sql, params = next((sql, params) for sql, params in db.calls if "UPDATE knowledge" in sql)
        self.assertNotIn("original_pdf=", sql)
        self.assertEqual(params, ("rejected", "Unreadable fixture", ORG, OWNER, DOC))

    def test_search_is_reviewed_only_and_never_falls_back_to_all_groups(self):
        db = ScriptedDatabase([("FROM knowledge.private_report_documents d", [
            (DOC, "Synthetic report", "Fixture bank", 1, "A reviewed fixture contains encryption.", .1)])])
        result = db.repository().search(ORG, OWNER, "encryption", "Fixture bank")
        self.assertEqual(result["results"][0]["page_number"], 1)
        sql, params = db.calls[1]
        self.assertIn("d.review_state='reviewed'", sql)
        self.assertIn("d.source_group=%s", sql)
        self.assertIn("p.organization_id=%s AND p.owner_subject=%s", sql)
        self.assertIn("plainto_tsquery", sql)
        self.assertEqual(params, ("encryption", ORG, OWNER, ORG, OWNER, "Fixture bank", "encryption"))
        for group in ("", " "):
            with self.assertRaises(HTTPException):
                db.repository().search(ORG, OWNER, "encryption", group)

    def test_database_failure_does_not_expose_private_parameter_details(self):
        @contextmanager
        def failed(_org):
            raise RuntimeError("private-report-content-in-database-error")
            yield
        repo = library.ReportRepository(failed, Mock(), Mock())
        with self.assertRaises(HTTPException) as cm:
            repo.list_documents(ORG, OWNER)
        self.assertEqual(cm.exception.detail, "REPORT_LIBRARY_STORAGE_ERROR")
        self.assertTrue(cm.exception.__suppress_context__)


class APITests(unittest.TestCase):
    def setUp(self):
        self.repository = Mock(spec=library.ReportRepository)
        self.repository.ingest.return_value = {"document": library._document(document_row()), "duplicate": False}
        self.app = make_app(self.repository)
        self.slot = threading.BoundedSemaphore(1)
        active = patch.object(library, "PDF_SLOT", self.slot)
        active.start()
        self.addCleanup(active.stop)

    def upload(self, headers=None, body=PDF, read_counter=None):
        return asyncio.run(call_app(self.app, "POST", "/api/report-library/documents", body,
            headers or {"content-type": "application/pdf", "x-kalisec-pdf-metadata": header()}, read_counter))

    def assert_slot_released(self):
        self.assertTrue(self.slot.acquire(blocking=False))
        self.assertFalse(self.slot.acquire(blocking=False))
        self.slot.release()

    def test_upload_uses_metadata_header_and_returns_private_created_response(self):
        status, data, headers = self.upload()
        self.assertEqual(status, 201)
        self.assertFalse(json.loads(data)["duplicate"])
        self.assertEqual(headers[b"cache-control"], b"no-store")
        self.repository.authorize.assert_called_once_with(ORG, OWNER, True)
        args = self.repository.ingest.call_args.args
        self.assertEqual(args, (ORG, OWNER, METADATA, PDF))
        self.assert_slot_released()

    def test_duplicate_upload_returns_existing_document_without_new_id(self):
        self.repository.ingest.return_value["duplicate"] = True
        status, data, _headers = self.upload()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["document"]["id"], DOC)

    def test_unauthorized_upload_does_not_read_body(self):
        self.repository.authorize.side_effect = HTTPException(403, "Insufficient permissions")
        reads = []
        status, _body, _headers = self.upload(read_counter=reads)
        self.assertEqual(status, 403)
        self.assertFalse(reads)
        self.repository.ingest.assert_not_called()

    def test_busy_upload_does_not_read_body_or_release_another_request(self):
        self.assertTrue(self.slot.acquire(blocking=False))
        reads = []
        status, data, headers = self.upload(read_counter=reads)
        self.assertEqual(status, 429)
        self.assertEqual(json.loads(data)["detail"], "REPORT_LIBRARY_BUSY")
        self.assertEqual(headers[b"retry-after"], b"5")
        self.assertFalse(reads)
        self.assertFalse(self.slot.acquire(blocking=False))
        self.slot.release()

    def test_body_limit_checks_actual_stream_even_when_length_claims_less(self):
        with patch.object(library, "MAX_PDF_BYTES", 10):
            status, data, _headers = self.upload(headers={
                "content-type": "application/pdf", "content-length": "1",
                "x-kalisec-pdf-metadata": header()}, body=b"%PDF-" + b"x" * 20)
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(data)["detail"], "PDF_INPUT_TOO_LARGE")
        self.repository.ingest.assert_not_called()
        self.assert_slot_released()

    def test_wrong_media_type_and_metadata_fail_without_ingestion(self):
        for headers in [{"content-type": "text/plain", "x-kalisec-pdf-metadata": header()},
                        {"content-type": "application/pdf", "x-kalisec-pdf-metadata": "invalid"}]:
            status, _data, _headers = self.upload(headers=headers)
            self.assertIn(status, (400, 415))
            self.assert_slot_released()
        self.repository.ingest.assert_not_called()

    def test_search_uses_post_body_and_requires_source_group(self):
        self.repository.search.return_value = {"results": [], "q": "fixture", "source_group": "Fixture bank"}
        status, _data, _headers = asyncio.run(call_app(self.app, "POST", "/api/report-library/search",
            json.dumps({"q": "fixture", "source_group": "Fixture bank"}).encode(), {"content-type": "application/json"}))
        self.assertEqual(status, 200)
        self.repository.search.assert_called_once_with(ORG, OWNER, "fixture", "Fixture bank")
        status, _data, _headers = asyncio.run(call_app(self.app, "POST", "/api/report-library/search",
            b'{"q":"fixture"}', {"content-type": "application/json"}))
        self.assertEqual(status, 422)
        status, _data, _headers = asyncio.run(call_app(self.app, "GET", "/api/report-library/search"))
        self.assertEqual(status, 405)

    def test_private_validation_errors_never_echo_search_or_review_text(self):
        secret = "private-fixture-only-do-not-echo"
        cases = [
            ("/api/report-library/search", {"q": secret}, "REPORT_SEARCH_INVALID"),
            (f"/api/report-library/documents/{DOC}/review",
             {"decision": "invalid", "notes": secret}, "REPORT_REVIEW_INVALID"),
        ]
        for path, payload, code in cases:
            with self.subTest(path=path):
                status, data, _headers = asyncio.run(call_app(self.app, "POST", path,
                    json.dumps(payload).encode(), {"content-type": "application/json"}))
                self.assertEqual(status, 422)
                self.assertEqual(json.loads(data), {"detail": code})
                self.assertNotIn(secret.encode(), data)
        self.repository.review.assert_not_called()
        self.repository.search.assert_not_called()

    def test_private_json_is_bounded_by_actual_bytes_and_not_claimed_length(self):
        with patch.object(library, "MAX_JSON_BYTES", 128):
            status, data, _headers = asyncio.run(call_app(self.app, "POST", "/api/report-library/search",
                json.dumps({"q": "x" * 200, "source_group": "Fixture bank"}).encode(),
                {"content-type": "application/json", "content-length": "1"}))
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(data), {"detail": "REPORT_INPUT_TOO_LARGE"})
        self.repository.search.assert_not_called()

    def test_private_json_rejects_duplicate_fields_without_echo(self):
        status, data, _headers = asyncio.run(call_app(self.app, "POST", "/api/report-library/search",
            b'{"q":"private-fixture-only","q":"fixture","source_group":"Fixture bank"}',
            {"content-type": "application/json"}))
        self.assertEqual(status, 422)
        self.assertEqual(json.loads(data), {"detail": "REPORT_SEARCH_INVALID"})
        self.assertNotIn(b"private-fixture-only", data)
        self.repository.search.assert_not_called()

    def test_private_json_authorization_precedes_body_reads(self):
        self.repository.authorize.side_effect = HTTPException(403, "Insufficient permissions")
        for path in ("/api/report-library/search", f"/api/report-library/documents/{DOC}/review"):
            reads = []
            status, _data, _headers = asyncio.run(call_app(self.app, "POST", path,
                b'{"private":"fixture"}', {"content-type": "application/json"}, reads))
            self.assertEqual(status, 403)
            self.assertFalse(reads)
        self.repository.review.assert_not_called()
        self.repository.search.assert_not_called()

    def test_review_preserves_valid_unicode_notes(self):
        self.repository.review.return_value = {"document": library._document(document_row("reviewed"))}
        notes = "Reviewed sample page.\nتمت المراجعة"
        status, _data, headers = asyncio.run(call_app(self.app, "POST", f"/api/report-library/documents/{DOC}/review",
            json.dumps({"decision": "reviewed", "notes": notes}, ensure_ascii=False).encode(),
            {"content-type": "application/json"}))
        self.assertEqual(status, 200)
        self.assertEqual(headers[b"cache-control"], b"no-store")
        args = self.repository.review.call_args.args
        self.assertEqual(args[:2], (ORG, OWNER))
        self.assertEqual(str(args[2]), DOC)
        self.assertEqual(args[3:], ("reviewed", notes))

    def test_private_json_upload_timeout_is_fixed_code(self):
        class SlowRequest:
            headers = {"content-type": "application/json"}
            async def stream(self):
                await asyncio.sleep(5)
                yield b"{}"
        with patch.object(library, "JSON_TIMEOUT", .01):
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(library._read_private_input(SlowRequest(), library.SearchInput, "REPORT_SEARCH_INVALID"))
        self.assertEqual(cm.exception.status_code, 408)
        self.assertEqual(cm.exception.detail, "REPORT_REQUEST_TIMEOUT")

    def test_file_is_owner_scoped_and_attachment_only(self):
        self.repository.file.return_value = (PDF, "تقرير.pdf")
        status, data, headers = asyncio.run(call_app(self.app, "GET", f"/api/report-library/documents/{DOC}/file"))
        self.assertEqual(status, 200)
        self.assertEqual(data, PDF)
        self.assertTrue(headers[b"content-disposition"].startswith(b"attachment;"))
        self.assertIn(b"filename*=UTF-8''", headers[b"content-disposition"])
        self.assertEqual(headers[b"cache-control"], b"no-store")
        self.repository.file.assert_called_once()
        self.assertEqual(self.repository.file.call_args.args[:2], (ORG, OWNER))

    def test_parser_does_not_block_health_and_cancelled_caller_keeps_capacity_until_done(self):
        started = threading.Event()
        finish = threading.Event()
        completed = threading.Event()
        def slow_ingest(*_args):
            started.set()
            try:
                if not finish.wait(3):
                    raise RuntimeError("Synthetic worker release timeout")
                return {"document": library._document(document_row()), "duplicate": False}
            finally:
                completed.set()
        self.repository.ingest.side_effect = slow_ingest
        async def scenario():
            task = asyncio.create_task(call_app(self.app, "POST", "/api/report-library/documents", PDF,
                {"content-type": "application/pdf", "x-kalisec-pdf-metadata": header()}))
            try:
                for _ in range(100):
                    if started.is_set():
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(started.is_set())
                status, _data, _headers = await call_app(self.app, "GET", "/health/live")
                self.assertEqual(status, 200)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertFalse(self.slot.acquire(blocking=False))
            finally:
                finish.set()
            for _ in range(100):
                if completed.is_set():
                    await asyncio.sleep(.05)
                    break
                await asyncio.sleep(.01)
            self.assertTrue(completed.is_set())
            self.assert_slot_released()
        asyncio.run(scenario())


def minimal_pdf():
    content = b"BT /F1 12 Tf 30 100 Td (Synthetic library fixture.) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"endstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    start = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(output)


class WorkerRunnerTests(unittest.TestCase):
    def fake_worker(self, source):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "worker.py"
        path.write_text(source)
        return path

    def test_real_worker_through_bounded_parent_preserves_page_text(self):
        result = library._run_pdf_worker(minimal_pdf())
        self.assertEqual(result["page_count"], 1)
        self.assertIn("Synthetic library fixture.", result["pages"][0]["text"])
        self.assertEqual(result["extractable_page_count"], 1)

    def test_real_worker_rejection_is_fixed_code(self):
        with self.assertRaises(HTTPException) as cm:
            library._run_pdf_worker(b"%PDF-private-fixture-invalid")
        self.assertEqual(cm.exception.status_code, 422)
        self.assertNotIn("private-fixture", cm.exception.detail)

    def test_child_environment_does_not_include_database_credentials(self):
        source = "import os,sys\nsys.stdin.buffer.read()\nassert 'DATABASE_URL' not in os.environ\nprint(" + repr(json.dumps(extraction())) + ")\n"
        worker = self.fake_worker(source)
        with patch.dict(library.os.environ, {"DATABASE_URL": "private-fixture-credential"}):
            result = library._run_pdf_worker(PDF, worker)
        self.assertEqual(result["extractable_page_count"], 1)

    def test_parent_caps_child_output_incrementally(self):
        worker = self.fake_worker("import sys\nsys.stdin.buffer.read()\nsys.stdout.write('x'*10000)\n")
        with patch.object(library, "MAX_WORKER_BYTES", 64):
            with self.assertRaises(HTTPException) as cm:
                library._run_pdf_worker(PDF, worker)
        self.assertEqual(cm.exception.detail, "PDF_WORKER_OUTPUT_LIMIT")

    def test_parent_wall_timeout_terminates_child(self):
        worker = self.fake_worker("import time,sys\nsys.stdin.buffer.read()\ntime.sleep(10)\n")
        started = time.monotonic()
        with patch.object(library, "WORKER_TIMEOUT", .1):
            with self.assertRaises(HTTPException) as cm:
                library._run_pdf_worker(PDF, worker)
        self.assertEqual(cm.exception.detail, "PDF_WORKER_TIMEOUT")
        self.assertLess(time.monotonic() - started, 3)

    def test_bad_worker_protocol_never_echoes_output(self):
        for raw in ['{"ok":true,"ok":false}', '{"ok":false,"error":{"code":["private-output"]}}', 'private-output']:
            worker = self.fake_worker("import sys\nsys.stdin.buffer.read()\nprint(" + repr(raw) + ")\n")
            with self.assertRaises(HTTPException) as cm:
                library._run_pdf_worker(PDF, worker)
            self.assertEqual(cm.exception.detail, "PDF_WORKER_PROTOCOL_INVALID")


if __name__ == "__main__":
    unittest.main(verbosity=2)
