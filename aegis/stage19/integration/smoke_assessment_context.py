"""Offline fictional import -> immutable context -> exact model input smoke check."""
import hashlib
import json
import os
from pathlib import Path
import sys
import types
import uuid

from fastapi import FastAPI

os.environ["KALIL_SOURCE_RUNNER"] = "false"
os.environ["KALIL_EVIDENCE_RUNNER"] = "false"
stub = types.ModuleType("app")
stub.tenant_context = lambda: ("00000000-0000-0000-0000-000000000001", "fixture-owner")
stub.scoped_connection = lambda *args: None
stub.require_portal_role = lambda *args, **kwargs: None
stub.portal_audit = lambda *args, **kwargs: None
sys.modules["app"] = stub

from assessment_context.burp_xml import parse_isolated
from assessment_context.evidence import build_manifest, install_assessment_context
from assessment_context.evidence_qwen import prepare_input, validate_review
from source_intake.source_intake import install_source_intake

sample = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/fictional-burp-items.xml")
raw = sample.read_bytes()
parsed = parse_isolated(raw)
records = parsed["records"]
assert len(records) == 2 and records[0]["index"] != records[1]["index"]
assert records[0]["request_sha256"] == records[1]["request_sha256"]
assert "sample-header-credential" not in json.dumps(parsed)
assert "sample-cookie-credential" not in json.dumps(parsed)
assert "sample-body-credential" not in json.dumps(parsed)
artifact_id = str(uuid.uuid4())
for record in records:
    record.update(id=str(uuid.uuid4()), artifact_id=artifact_id, artifact_sha256=hashlib.sha256(raw).hexdigest())
operation = {"id": str(uuid.uuid4()), "application_id": str(uuid.uuid4()), "assessment_id": str(uuid.uuid4()),
             "name": "Fictional member listing", "method": "GET", "path": "/v1/groups/{groupId}/members", "source": "fictional fixture"}
declared = {"title": "Fictional evidence review", "role_label": "Fixture reader", "workflow_step": "View test group",
            "expected_behavior": "The reader may view the group assigned in the test fixture.",
            "policy_reference": "Fictional fixture policy", "scenario_id": None, "source_selection": None}
manifest = build_manifest(operation, declared, records)
copied, prompt, digest, references = prepare_input(manifest)
assert copied["evidence"][0]["id"] != copied["evidence"][1]["id"]
assert digest == hashlib.sha256(prompt).hexdigest() and json.loads(prompt)["operation"]["id"] == operation["id"]
assert manifest["missing_context"] and len(prompt) <= 16000
validate_review({"summary": "Fictional offline contract check.", "observations": [
    {"text": "The imported fixture contains a response.", "reference_ids": ["evidence:" + records[0]["id"]]}],
    "missing_context": ["No independent policy validation."], "conclusion": "evidence_insufficient", "limitations": []}, references)
app = FastAPI()
install_source_intake(app)
repository = install_assessment_context(app)
assert app.state.assessment_context_repository is repository
paths = {route.path for route in app.routes}
assert "/api/assessment-context/imports" in paths
assert "/api/assessment-context/contexts/{context_id}/reviews" in paths
assert "/api/assessment-context/contexts/{context_id}/export" in paths
assert "/api/source-code/uploads" in paths
print("Offline XML parsing, duplicate preservation, credential redaction, bounded context and route registration passed.")
