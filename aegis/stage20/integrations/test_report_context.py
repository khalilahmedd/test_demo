"""Reviewed PDF source selection, integrity and assessment-context compatibility."""
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integrations import report_context as reports

DOC = "20000000-0000-4000-8000-000000000001"
OP = "30000000-0000-4000-8000-000000000001"
KEY = "40000000-0000-4000-8000-000000000001"
ORG = "10000000-0000-4000-8000-000000000001"


def selection(**changes):
    value = {"source_group": "Fictional Client", "pages": [{"document_id": DOC,
              "page_number": 2, "start_char": 0, "end_char": 23}]}
    value.update(changes)
    return value


class Cursor:
    def __init__(self, rows): self.rows, self.calls = list(rows), []
    def execute(self, query, values): self.calls.append((query, values))
    def fetchone(self): return self.rows.pop(0)


def row(content="Review evidence sources."):
    return (DOC, "Fictional review", "Fictional Client", "a"*64,
            datetime(2026, 1, 1, tzinfo=timezone.utc), content, "text_extracted")


def frozen():
    return reports.load_excerpts(Cursor([row()]), ORG, "alice", selection())


class SelectionTests(unittest.TestCase):
    def test_selection_is_exact_and_bounded(self):
        for value in [[], {**selection(), "url": "https://example.invalid"},
                      selection(pages=[]), selection(pages=selection()["pages"]*2),
                      selection(source_group=" Fictional Client")]:
            with self.assertRaises(HTTPException): reports.validate_selection(value)
        for key, invalid in [("page_number", True), ("start_char", -1), ("end_char", 2001), ("document_id", DOC.upper())]:
            if key == "document_id" and invalid == DOC:
                invalid = "not-a-uuid"
            page = {**selection()["pages"][0], key: invalid}
            with self.assertRaises(HTTPException): reports.validate_selection(selection(pages=[page]))

    def test_only_exact_reviewed_owner_group_pages_are_read(self):
        cursor = Cursor([row()])
        result = reports.load_excerpts(cursor, ORG, "alice", selection())
        self.assertIn("kalisec.library_subject", cursor.calls[0][0])
        query, args = cursor.calls[1]
        self.assertIn("d.review_state='reviewed'", query)
        self.assertIn("FOR SHARE OF d", query)
        self.assertEqual(args, (ORG, "alice", DOC, ORG, "alice", 2, "Fictional Client"))
        self.assertEqual(result[0]["text"], "Review evidence sources")
        self.assertEqual(result[0]["document_sha256"], "a"*64)
        self.assertEqual(result[0]["page_number"], 2)
        self.assertEqual(result[0]["excerpt_sha256"], hashlib.sha256(result[0]["text"].encode()).hexdigest())

    def test_absent_or_unreviewed_page_has_one_fixed_error(self):
        with self.assertRaises(HTTPException) as caught:
            reports.load_excerpts(Cursor([None]), ORG, "alice", selection())
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (404, "EVIDENCE_DOCUMENT_NOT_REVIEWED"))

    def test_unicode_offsets_use_codepoints_and_bytes_are_bounded(self):
        page = selection()["pages"][0]
        value = selection(pages=[{**page, "start_char": 1, "end_char": 3}])
        result = reports.load_excerpts(Cursor([row("A😀بZ")]), ORG, "alice", value)
        self.assertEqual(result[0]["text"], "😀ب")
        value = selection(pages=[{**page, "start_char": 0, "end_char": 2000}])
        with self.assertRaises(HTTPException) as caught:
            reports.load_excerpts(Cursor([row("😀"*2000)]), ORG, "alice", value)
        self.assertEqual(caught.exception.status_code, 413)

    def test_range_outside_page_and_image_only_page_are_rejected(self):
        for candidate in [row("short"), (*row()[:-1], "no_extractable_text")]:
            with self.assertRaises(HTTPException):
                reports.load_excerpts(Cursor([candidate]), ORG, "alice", selection())

    def test_frozen_passages_reject_tampered_text_or_citation(self):
        for field, invalid in [("text", "Invented reference data."), ("reference_id", "document:forged"),
                               ("excerpt_sha256", "0"*64), ("source_group", ""), ("end_char", 25)]:
            item = frozen()[0]
            item[field] = invalid
            with self.assertRaises(HTTPException): reports.validate_frozen([item])

    def test_request_keeps_question_separate_from_expected_business_policy(self):
        body = {"operation_id": OP, "title": "Reference review", "question": "Summarize the control lesson.",
                **selection(), "idempotency_key": KEY}
        result = reports.request_payload(body)
        self.assertEqual(result["expected_behavior"], "")
        self.assertEqual(result["reference_question"], body["question"])
        self.assertEqual(result["document_selection"], selection())
        self.assertEqual(result["evidence_ids"], [])

    def test_manifest_preserves_page_provenance_and_rejects_overflow(self):
        helpers = ModuleType("code_explorer")
        helpers.canonical_bytes = lambda x: json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        manifest = {"declared_context": {}, "coverage": {}, "limitations": [], "references": []}
        with patch.dict(sys.modules, {"code_explorer": helpers}):
            value = reports.extend_manifest(manifest, frozen(), "What does this passage establish?")
            self.assertEqual(value["references"][0]["kind"], "document")
            self.assertIn("PDF page 2", value["references"][0]["label"])
            self.assertIn("historical reference", value["limitations"][0])
            with self.assertRaises(HTTPException) as caught:
                reports.extend_manifest({"declared_context": {}, "coverage": {}, "limitations": ["X"*12000], "references": []}, frozen(), "Explain.")
            self.assertEqual(caught.exception.status_code, 413)


class ModelProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("pdf_evidence_model_protocol", ROOT/"context_bridge/evidence_qwen.py")
        cls.model = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.model)

    def manifest(self, documents=True):
        value = {"schema_version": "kalisec.context.v1", "operation": {}, "declared_context": {},
                 "evidence": [], "source_evidence": [], "missing_context": [], "limitations": [],
                 "references": [{"id": "operation:"+OP, "kind": "operation", "label": "GET /example"}], "coverage": {}}
        if documents:
            item = frozen()[0]
            value["document_evidence"] = [item]
            value["declared_context"]["reference_question"] = "Explain the reviewed control lesson."
            value["references"].append({"id": item["reference_id"], "kind": "document", "label": "Fictional review — PDF page 2"})
        return value

    def test_legacy_context_and_pdf_context_both_prepare(self):
        for documents in (False, True):
            value, raw, digest, refs = self.model.prepare_input(self.manifest(documents))
            self.assertEqual(digest, hashlib.sha256(raw).hexdigest())
            self.assertEqual(value["generation_profile"]["model"], "Qwen3-32B")
            self.assertEqual(any(ref.startswith("document:") for ref in refs), documents)

    def test_orphan_document_reference_is_rejected(self):
        value = self.manifest()
        del value["document_evidence"]
        with self.assertRaises(HTTPException): self.model.prepare_input(value)
        value = self.manifest()
        value["references"].pop()
        with self.assertRaises(HTTPException): self.model.prepare_input(value)

    def test_document_summary_requires_document_citation(self):
        manifest = self.manifest()
        refs = [r["id"] for r in manifest["references"]]
        result = {"summary": "The report discusses evidence provenance.",
                  "observations": [{"text": "A reviewed passage is present.", "reference_ids": [refs[0]]}],
                  "missing_context": [], "conclusion": "context_summary", "limitations": []}
        with self.assertRaises(HTTPException): self.model.validate_review(result, refs)
        result["observations"][0]["reference_ids"] = [refs[1]]
        self.assertIs(self.model.validate_review(result, refs), result)

    def test_insufficient_evidence_can_abstain_without_fabricating_citation(self):
        refs = [r["id"] for r in self.manifest()["references"]]
        result = {"summary": "The selected passage does not answer the question.", "observations": [],
                  "missing_context": ["Relevant report pages are missing."], "conclusion": "evidence_insufficient", "limitations": []}
        self.assertIs(self.model.validate_review(result, refs), result)


class ReportRouteTests(unittest.TestCase):
    def setUp(self):
        from fastapi import FastAPI
        from fastapi.responses import JSONResponse
        from fastapi.testclient import TestClient
        self.repository = Mock()
        self.repository.create_context.return_value = {"duplicate": False, "context": {"id": KEY}}
        application = FastAPI()
        application.state.assessment_context_repository = self.repository
        application.add_api_route("/api/report-library/documents", lambda: {})
        application.add_api_route("/api/report-library/search", lambda: {})
        host = ModuleType("app")
        host.tenant_context = lambda: (ORG, "alice")
        helpers = ModuleType("code_explorer")
        helpers.private_json = lambda value, status=200: JSONResponse(value, status_code=status)
        async def read_json(request, maximum):
            raw = await request.body()
            if len(raw) > maximum:
                raise HTTPException(413, "FIXTURE_BODY_LIMIT")
            try:
                return json.loads(raw)
            except ValueError:
                raise HTTPException(422, "FIXTURE_JSON_INVALID") from None
        self.read_json = AsyncMock(side_effect=read_json)
        helpers.read_json_request = self.read_json
        with patch.dict(sys.modules, {"app": host, "code_explorer": helpers}):
            reports.install_report_context(application)
        self.client = TestClient(application)

    def tearDown(self):
        self.client.close()

    def body(self):
        return {"operation_id": OP, "title": "Reviewed report lesson", "question": "What control lesson is documented?",
                **selection(), "idempotency_key": KEY}

    def test_authorization_precedes_body_read_and_json_validation(self):
        self.repository.authorize.side_effect = HTTPException(403, "Insufficient permissions")
        result = self.client.post("/api/report-knowledge/contexts", content=b"not-json-private-sentinel", headers={"content-type": "application/json"})
        self.assertEqual(result.status_code, 403)
        self.read_json.assert_not_awaited()
        self.repository.create_context.assert_not_called()
        self.repository.authorize.assert_called_once_with(ORG, "alice", True)

    def test_unknown_or_malformed_selection_is_rejected_before_repository(self):
        for body in ({**self.body(), "unrequested": "private-sentinel"},
                     {**self.body(), "pages": [{**selection()["pages"][0], "unknown": "private-sentinel"}]},
                     {**self.body(), "pages": "private-sentinel"}):
            with self.subTest(body=body):
                result = self.client.post("/api/report-knowledge/contexts", json=body)
                self.assertEqual(result.status_code, 422)
                self.assertEqual(result.json()["detail"], "EVIDENCE_DOCUMENT_SELECTION_INVALID")
                self.assertNotIn("private-sentinel", result.text)
        self.repository.create_context.assert_not_called()

    def test_valid_selection_uses_existing_repository_and_separate_question(self):
        result = self.client.post("/api/report-knowledge/contexts", json=self.body())
        self.assertEqual(result.status_code, 201)
        self.repository.authorize.assert_called_once_with(ORG, "alice", True)
        org, subject, request = self.repository.create_context.call_args.args
        self.assertEqual((org, subject), (ORG, "alice"))
        self.assertEqual(request["document_selection"], selection())
        self.assertEqual(request["reference_question"], self.body()["question"])
        self.assertEqual(request["expected_behavior"], "")
        self.assertEqual(request["policy_reference"], "")
        self.assertEqual(request["evidence_ids"], [])
        self.repository.enqueue_review.assert_not_called()


if __name__ == "__main__":
    unittest.main()
