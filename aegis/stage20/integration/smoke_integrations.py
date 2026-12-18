"""Offline image gate for settings and reviewed PDF context composition.

Runs with Docker networking disabled. No GitLab, Kubernetes API, database,
model generation or assessment target is contacted by this check.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import types

from fastapi import FastAPI, HTTPException
from pypdf import PdfReader

base = Path(__file__).resolve().parent
os.environ["KALIL_SOURCE_RUNNER"] = "false"
os.environ["KALIL_EVIDENCE_RUNNER"] = "false"
subprocess.run([sys.executable, str(base / "smoke_private_pdf.py")], check=True, timeout=150)

stub = types.ModuleType("app")
stub.tenant_context = lambda: ("10000000-0000-4000-8000-000000000001", "fixture-owner")
stub.scoped_connection = lambda *args: None
stub.require_portal_role = lambda *args, **kwargs: None
stub.portal_audit = lambda *args, **kwargs: None
sys.modules["app"] = stub

from code_explorer import install_code_explorer
from source_intake.source_intake import install_source_intake
from assessment_context.evidence import build_manifest, install_assessment_context
from assessment_context.evidence_qwen import prepare_input, validate_review
from report_library import install_report_library
from integrations.gitlab_settings import install_gitlab_settings
from integrations.capabilities import install_capabilities
from integrations.report_context import install_report_context, load_excerpts, extend_manifest, request_payload

app = FastAPI()
install_code_explorer(app)
install_source_intake(app)
install_assessment_context(app)
install_report_library(app)
before = {(r.path, tuple(sorted(getattr(r, "methods", ()) or ()))) for r in app.routes}
install_gitlab_settings(app)
install_capabilities(app)
install_report_context(app)
after = {(r.path, tuple(sorted(getattr(r, "methods", ()) or ()))) for r in app.routes}
assert before <= after, "An inherited route disappeared"
assert {"/api/integrations/capabilities", "/api/integrations/gitlab",
        "/api/integrations/gitlab/origins", "/api/integrations/gitlab/connectors",
        "/api/integrations/gitlab/connectors/{identifier}/test",
        "/api/report-knowledge/capabilities", "/api/report-knowledge/contexts"} <= {r.path for r in app.routes}

sample = base / "sample-assessment.pdf"
full_text = PdfReader(sample).pages[1].extract_text()
assert full_text and "provenance" in full_text.lower()
org, owner = stub.tenant_context()
doc = "20000000-0000-4000-8000-000000000001"
op = "30000000-0000-4000-8000-000000000001"
key = "40000000-0000-4000-8000-000000000001"
selection = {"source_group": "Fictional reference library", "pages": [{
    "document_id": doc, "page_number": 2, "start_char": 0,
    "end_char": min(len(full_text), 1800)}]}

class FictionalCursor:
    def execute(self, query, values):
        if "FOR SHARE OF d" in query:
            assert values == (org, owner, doc, org, owner, 2, selection["source_group"])
    def fetchone(self):
        return (doc, "Fictional assessment reference", selection["source_group"],
                hashlib.sha256(sample.read_bytes()).hexdigest(),
                datetime(2026, 12, 18, tzinfo=timezone.utc), full_text, "text_extracted")

payload = request_payload({"operation_id": op, "title": "Fictional document context",
    "question": "Which evidence provenance requirements does the passage describe?",
    **selection, "idempotency_key": key})
assert payload["expected_behavior"] == "", "A question became an asserted policy"
operation = {"id": op, "application_id": "50000000-0000-4000-8000-000000000001",
             "assessment_id": "60000000-0000-4000-8000-000000000001",
             "name": "Fictional record list", "method": "GET", "path": "/example/records",
             "source": "fictional fixture"}
manifest = build_manifest(operation, payload, [])
excerpts = load_excerpts(FictionalCursor(), org, owner, selection)
extend_manifest(manifest, excerpts, payload["reference_question"])
copied, prompt, digest, refs = prepare_input(manifest)
assert copied["document_evidence"][0]["text"] == full_text[:selection["pages"][0]["end_char"]]
assert copied["document_evidence"][0]["document_sha256"] == hashlib.sha256(sample.read_bytes()).hexdigest()
assert hashlib.sha256(prompt).hexdigest() == digest
assert json.loads(prompt)["generation_profile"]["model"] == "Qwen3-32B"
assert len(prompt) <= 16000
response = {"summary": "The selected historical report discusses evidence provenance.",
    "observations": [{"text": "The reviewed fictional passage is available with a page citation.",
                      "reference_ids": [excerpts[0]["reference_id"]]}],
    "missing_context": ["Current runtime evidence has not been supplied."],
    "conclusion": "context_summary", "limitations": ["Historical reference only."]}
validate_review(response, refs)
response["observations"][0]["reference_ids"] = ["operation:" + op]
try:
    validate_review(response, refs)
except HTTPException as error:
    assert error.detail == "EVIDENCE_MODEL_RESPONSE_INVALID"
else:
    raise AssertionError("Document summary accepted without a document citation")
print("Offline settings routes, inherited module composition, fictional PDF page provenance and cited Qwen input contracts passed.")
